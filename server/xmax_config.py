"""Xmax's instance-scoped permanent credentials."""

from .role_provider_config import RoleProviderConfigService
from .xmax_media import ADAPTIVE_QUALITY, MODEL, MODELS, SDK_VERSION


class XmaxConfigService(RoleProviderConfigService):
    provider = "xmax"
    name = "Xmax"
    key_prefix = "uk-"

    @staticmethod
    def _public(record=None, storage_available=True):
        # Advertise defaults and capabilities. The active preferences live in
        # /api/settings and never belong in the Windows credential record.
        return dict(RoleProviderConfigService._public(record, storage_available),
                    model=MODEL, adaptive_quality=ADAPTIVE_QUALITY, sdk_version=SDK_VERSION,
                    models=list(MODELS), manual_quality=True)
