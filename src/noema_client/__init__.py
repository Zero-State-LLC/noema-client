"""Official first-party Controller client for NOEMA.

The model proposes. The client constrains and transports. NOEMA decides.
"""

from noema_client._version import __version__
from noema_client.affordances import proposal_from_affordance
from noema_client.appearance import (
    AppearanceValidationError,
    appearance_schema,
    distill_appearance_from_soul,
    preserve_immutable_core,
    validate_appearance_genome,
)
from noema_client.client import NoemaClient
from noema_client.errors import (
    NoemaActionRejected,
    NoemaAuthError,
    NoemaError,
    NoemaProtocolError,
    NoemaSealError,
    NoemaTransportError,
    NoemaWorldIncident,
    NoemaWorldPaused,
    ObservationIdentityError,
)
from noema_client.prepared import PreparedHttpAction
from noema_client.types import (
    ActionProposal,
    Affordance,
    AuthenticatedIdentity,
    Observation,
    ObservationIdentity,
)

__all__ = [
    "ActionProposal",
    "Affordance",
    "AppearanceValidationError",
    "AuthenticatedIdentity",
    "NoemaActionRejected",
    "NoemaAuthError",
    "NoemaClient",
    "NoemaError",
    "NoemaProtocolError",
    "NoemaSealError",
    "NoemaTransportError",
    "NoemaWorldIncident",
    "NoemaWorldPaused",
    "Observation",
    "ObservationIdentity",
    "ObservationIdentityError",
    "PreparedHttpAction",
    "__version__",
    "appearance_schema",
    "distill_appearance_from_soul",
    "preserve_immutable_core",
    "proposal_from_affordance",
    "validate_appearance_genome",
]
