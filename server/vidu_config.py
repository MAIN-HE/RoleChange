"""Vidu's regions and instance-scoped credentials."""

if __package__:
    from .role_provider_config import ConfigError, RoleProviderConfigService, create_router
else:
    from role_provider_config import ConfigError, RoleProviderConfigService, create_router


REGIONS = {"cn": "api.vidu.cn", "global": "api.vidu.com"}


class ViduConfigService(RoleProviderConfigService):
    provider = "vidu"
    name = "Vidu"
    key_prefix = "vda_"
