"""What the two Processing algorithms share: the key, the estimate, the run loop and the log."""

from __future__ import annotations

from typing import Any, Dict, Iterable, Iterator, Optional, Tuple

from qgis.core import (
    QgsFeature,
    QgsFields,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingOutputNumber,
    QgsProcessingParameterAuthConfig,
    QgsProcessingParameterBoolean,
)
from qgis.PyQt.QtGui import QIcon

from .. import network, settings
from ..compat import make_field
from ..core.api import ApiError, Cancelled, TransportError, estimate
from ..core.batching import BulkRunner, Outcome
from ..core.mapping import OUTPUT_FIELDS, answer_to_attributes, unique_output_names


class MolluskAlgorithm(QgsProcessingAlgorithm):
    AUTHCFG = "AUTHCFG"
    ESTIMATE_ONLY = "ESTIMATE_ONLY"

    def __init__(self) -> None:
        super().__init__()
        self._api_key = ""
        self._key_source = ""

    # -- QgsProcessingAlgorithm boilerplate -----------------------------------------------------------------

    def group(self) -> str:
        return "Geocoding"

    def groupId(self) -> str:
        return "geocoding"

    def icon(self) -> QIcon:
        return QIcon(settings.ICON_PATH)

    def createInstance(self):
        return type(self)()

    def add_common_parameters(self) -> None:
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.ESTIMATE_ONLY,
                "Only estimate the records this run would use (send nothing)",
                defaultValue=False,
            )
        )
        p = QgsProcessingParameterAuthConfig(
            self.AUTHCFG, "API key (authentication configuration; empty = the plugin's saved key)", optional=True
        )
        self.addParameter(p)
        self.addOutput(QgsProcessingOutputNumber("RECORDS", "Records sent (the estimate)"))

    def prepareAlgorithm(self, parameters, context, feedback) -> bool:
        # The main thread: QGIS may ask for the master password here, never from the worker thread.
        authcfg = self.parameterAsString(parameters, self.AUTHCFG, context) if self.AUTHCFG in parameters else ""
        try:
            self._api_key, self._key_source = settings.load_api_key(authcfg or None)
        except RuntimeError as e:
            raise QgsProcessingException(str(e)) from e
        if not self._api_key:
            raise QgsProcessingException(
                "No API key. Set one in Plugins > Mollusk Geocoder > Settings (free keys at "
                "https://accounts.mollusk.io), or choose an authentication configuration."
            )
        return True

    # -- shared run logic ---------------------------------------------------------------------------------

    @staticmethod
    def output_fields(input_fields: QgsFields) -> Tuple[QgsFields, Dict[str, str]]:
        names = unique_output_names([f.name() for f in input_fields])
        out = QgsFields(input_fields)
        for name, kind, comment in OUTPUT_FIELDS:
            out.append(make_field(names[name], kind, comment))
        return out, names

    def check_estimate(self, client, records: int, estimate_only: bool, feedback) -> None:
        usage = None
        try:
            usage = client.usage()
        except (ApiError, TransportError) as e:
            if isinstance(e, ApiError) and e.fatal:
                raise QgsProcessingException(f"The API key was refused: {e}") from e
            feedback.pushWarning(f"Could not read the usage: {e}")
        check = estimate(records, self._api_key, usage)
        feedback.pushInfo(f"API key from {self._key_source}.")
        for line in check.messages:
            feedback.pushInfo(line)
        if estimate_only:
            return
        if not check.enough:
            raise QgsProcessingException(
                f"This run needs up to {records:,} records and {check.remaining:,} are left this month. "
                "Run it on fewer rows (a selection or a filter), or wait for the monthly reset."
            )

    def run_rows(
        self,
        client,
        kind: str,
        rows: Iterable[Tuple[Optional[Dict[str, Any]], QgsFeature]],
        total: int,
        feedback,
        inside_parcel: bool = False,
    ) -> Iterator[Outcome]:
        """Runs the rows through the bulk endpoint, with progress and cancel. Stops at a fatal API error with
        a clear message; the rows already done are kept."""

        def on_call(n: int, waited: float) -> None:
            if waited >= 1:
                feedback.pushDebugInfo(f"Waited {waited:.1f} s for the key's rate limit.")

        runner = BulkRunner(client, kind, inside_parcel=inside_parcel, on_call=on_call)
        done = 0
        try:
            for outcome in runner.run(rows):
                done += 1
                if total:
                    feedback.setProgress(100.0 * done / total)
                yield outcome
        except Cancelled:
            feedback.pushWarning(f"Cancelled after {done:,} of {total:,} rows; the output holds those rows.")
        except ApiError as e:
            feedback.reportError(
                f"Stopped after {done:,} of {total:,} rows: {e}. The output holds the rows done.", False
            )
        except TransportError as e:
            feedback.reportError(
                f"Stopped after {done:,} of {total:,} rows: network error {e}. The output holds the rows done.",
                False,
            )
        s = runner.stats
        feedback.pushInfo(
            f"Rows: {s.rows:,}. Sent: {s.sent:,} in {s.calls:,} calls (resent {s.resent:,}). "
            f"Answered (counted): {s.answered:,}. Item errors: {s.errors:,}. Empty rows: {s.empty:,}."
        )
        if client.last_rate.quota_remaining is not None:
            feedback.pushInfo(f"Records left this month: {client.last_rate.quota_remaining:,}.")
        if client.attribution:
            feedback.pushInfo(
                "Data attribution (show it where you show or share these results): " + "; ".join(client.attribution)
            )

    @staticmethod
    def attributes_for(outcome: Outcome, names: Dict[str, str]) -> Dict[str, Any]:
        attrs = answer_to_attributes(outcome.answer, outcome.error)
        return {names[k]: v for k, v in attrs.items()}

    @staticmethod
    def client_for(api_key: str, feedback):
        return network.make_client(api_key, feedback)
