from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf import wrappers_pb2 as _wrappers_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Iterable as _Iterable, Mapping as _Mapping, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class Domain(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    DOMAIN_BROADCAST: _ClassVar[Domain]
    DOMAIN_VEHICLE_SECURITY: _ClassVar[Domain]
    DOMAIN_INFOTAINMENT: _ClassVar[Domain]
    DOMAIN_AUTHD: _ClassVar[Domain]
    DOMAIN_ENERGY_DEVICE: _ClassVar[Domain]
    DOMAIN_ENERGY_DEVICE_AUTH: _ClassVar[Domain]

class Flags(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    FLAGS_NONE: _ClassVar[Flags]

class MessageFault_E(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    MESSAGEFAULT_ERROR_NONE: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_BUSY: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_TIMEOUT: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_UNKNOWN_KEY_ID: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_INACTIVE_KEY: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_INVALID_SIGNATURE: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_INVALID_TOKEN_OR_COUNTER: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_INSUFFICIENT_PRIVILEGES: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_INVALID_DOMAINS: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_INVALID_COMMAND: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_DECODING: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_INTERNAL: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_WRONG_PERSONALIZATION: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_BAD_PARAMETER: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_KEYCHAIN_IS_FULL: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_INCORRECT_EPOCH: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_IV_INCORRECT_LENGTH: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_TIME_EXPIRED: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_NOT_PROVISIONED_WITH_IDENTITY: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_COULD_NOT_HASH_METADATA: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_TIME_TO_LIVE_TOO_LONG: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_REMOTE_ACCESS_DISABLED: _ClassVar[MessageFault_E]
    MESSAGEFAULT_ERROR_REMOTE_SERVICE_REQUEST_NOT_SUPPORTED: _ClassVar[MessageFault_E]

class SignatureType(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    SIGNATURE_TYPE_AES_GCM: _ClassVar[SignatureType]
    SIGNATURE_TYPE_ECDSA: _ClassVar[SignatureType]
    SIGNATURE_TYPE_PRESENT_KEY: _ClassVar[SignatureType]
    SIGNATURE_TYPE_AES_GCM_TOKEN: _ClassVar[SignatureType]
    SIGNATURE_TYPE_ECDSA_PERSONALIZED: _ClassVar[SignatureType]
    SIGNATURE_TYPE_AES_GCM_PERSONALIZED: _ClassVar[SignatureType]
    SIGNATURE_TYPE_HMAC: _ClassVar[SignatureType]
    SIGNATURE_TYPE_RSA: _ClassVar[SignatureType]
    SIGNATURE_TYPE_HMAC_PERSONALIZED: _ClassVar[SignatureType]
    SIGNATURE_TYPE_AES_GCM_RESPONSE: _ClassVar[SignatureType]

class Tag(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    TAG_SIGNATURE_TYPE: _ClassVar[Tag]
    TAG_DOMAIN: _ClassVar[Tag]
    TAG_PERSONALIZATION: _ClassVar[Tag]
    TAG_EPOCH: _ClassVar[Tag]
    TAG_EXPIRES_AT: _ClassVar[Tag]
    TAG_COUNTER: _ClassVar[Tag]
    TAG_CHALLENGE: _ClassVar[Tag]
    TAG_FLAGS: _ClassVar[Tag]
    TAG_REQUEST_HASH: _ClassVar[Tag]
    TAG_FAULT: _ClassVar[Tag]
    TAG_END: _ClassVar[Tag]

class ExternalAuthType(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    EXTERNAL_AUTH_TYPE_INVALID: _ClassVar[ExternalAuthType]
    EXTERNAL_AUTH_TYPE_PRESENCE: _ClassVar[ExternalAuthType]
    EXTERNAL_AUTH_TYPE_MTLS: _ClassVar[ExternalAuthType]
    EXTERNAL_AUTH_TYPE_HERMES_COMMAND: _ClassVar[ExternalAuthType]

class DeliveryChannel(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    DELIVERY_CHANNEL_INVALID: _ClassVar[DeliveryChannel]
    DELIVERY_CHANNEL_LOCAL_HTTPS: _ClassVar[DeliveryChannel]
    DELIVERY_CHANNEL_HERMES_COMMAND: _ClassVar[DeliveryChannel]
    DELIVERY_CHANNEL_BLE: _ClassVar[DeliveryChannel]

class LocalParticipant(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    LOCAL_PARTICIPANT_INVALID: _ClassVar[LocalParticipant]
    LOCAL_PARTICIPANT_INSTALLER: _ClassVar[LocalParticipant]
    LOCAL_PARTICIPANT_CUSTOMER: _ClassVar[LocalParticipant]

class TeslaService(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    TESLA_SERVICE_INVALID: _ClassVar[TeslaService]
    TESLA_SERVICE_COMMAND: _ClassVar[TeslaService]

class AuthorizedClientType(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    AUTHORIZED_CLIENT_TYPE_INVALID: _ClassVar[AuthorizedClientType]
    AUTHORIZED_CLIENT_TYPE_CUSTOMER_MOBILE_APP: _ClassVar[AuthorizedClientType]
    AUTHORIZED_CLIENT_TYPE_VEHICLE: _ClassVar[AuthorizedClientType]

class WifiNetworkSecurityType(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    WIFI_NETWORK_SECURITY_TYPE_INVALID: _ClassVar[WifiNetworkSecurityType]
    WIFI_NETWORK_SECURITY_TYPE_NONE: _ClassVar[WifiNetworkSecurityType]
    WIFI_NETWORK_SECURITY_TYPE_DYNAMIC_WEP: _ClassVar[WifiNetworkSecurityType]
    WIFI_NETWORK_SECURITY_TYPE_WPA2_PERSONAL: _ClassVar[WifiNetworkSecurityType]
    WIFI_NETWORK_SECURITY_TYPE_WPA2_ENTERPRISE: _ClassVar[WifiNetworkSecurityType]

class NetworkDeviceState(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    NETWORK_DEVICE_STATE_INVALID: _ClassVar[NetworkDeviceState]
    NETWORK_DEVICE_STATE_UNMANAGED: _ClassVar[NetworkDeviceState]
    NETWORK_DEVICE_STATE_UNAVAILABLE: _ClassVar[NetworkDeviceState]
    NETWORK_DEVICE_STATE_IDLE: _ClassVar[NetworkDeviceState]
    NETWORK_DEVICE_STATE_ASSOCIATION: _ClassVar[NetworkDeviceState]
    NETWORK_DEVICE_STATE_CONFIGURATION: _ClassVar[NetworkDeviceState]
    NETWORK_DEVICE_STATE_READY: _ClassVar[NetworkDeviceState]
    NETWORK_DEVICE_STATE_DISCONNECT: _ClassVar[NetworkDeviceState]
    NETWORK_DEVICE_STATE_FAILURE: _ClassVar[NetworkDeviceState]

class NetworkDeviceStateReason(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    NETWORK_DEVICE_STATE_REASON_INVALID: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_NONE: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_CONFIG_FAILED: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_DHCP_FAILED: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_IP_ADDRESS_DUPLICATE: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_IP_CONFIG_EXPIRED: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_IP_CONFIG_UNAVAILABLE: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_IP_METHOD_UNSUPPORTED: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_NEW_ACTIVATION: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_NO_SECRETS: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_PPP_FAILED: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_SSID_NOT_FOUND: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_SIM_PIN_INCORRECT: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_SUPPLICANT_FAILED: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_REMOVED: _ClassVar[NetworkDeviceStateReason]
    NETWORK_DEVICE_STATE_REASON_MODEM_FAILED: _ClassVar[NetworkDeviceStateReason]

class EnergyAccumulationType(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    ENERGY_ACCUMULATION_TYPE_INVALID: _ClassVar[EnergyAccumulationType]
    ENERGY_ACCUMULATION_TYPE_LIFETIME: _ClassVar[EnergyAccumulationType]
    ENERGY_ACCUMULATION_TYPE_TODAY: _ClassVar[EnergyAccumulationType]
    ENERGY_ACCUMULATION_TYPE_SESSION: _ClassVar[EnergyAccumulationType]

class WCFaultStatusState(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    WC_FAULT_STATUS_STATE_INVALID: _ClassVar[WCFaultStatusState]
    WC_FAULT_STATUS_STATE_STARTUP: _ClassVar[WCFaultStatusState]
    WC_FAULT_STATUS_STATE_READY: _ClassVar[WCFaultStatusState]
    WC_FAULT_STATUS_STATE_CRITICAL_FAULT: _ClassVar[WCFaultStatusState]
    WC_FAULT_STATUS_STATE_NON_CRITICAL_FAULT: _ClassVar[WCFaultStatusState]
    WC_FAULT_STATUS_STATE_RETRY_PENDING: _ClassVar[WCFaultStatusState]
    WC_FAULT_STATUS_STATE_LOCKOUT: _ClassVar[WCFaultStatusState]
    WC_FAULT_STATUS_STATE_FOLDBACK: _ClassVar[WCFaultStatusState]
    WC_FAULT_STATUS_STATE_CHARGING: _ClassVar[WCFaultStatusState]
    WC_FAULT_STATUS_STATE_CONFIGURATION_REQUIRED: _ClassVar[WCFaultStatusState]

class WCChargeScheduleChargingStatus(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    WC_CHARGE_SCHEDULE_CHARGING_STATUS_INVALID: _ClassVar[WCChargeScheduleChargingStatus]
    WC_CHARGE_SCHEDULE_CHARGING_STATUS_UNCONFIGURED_DISABLED: _ClassVar[WCChargeScheduleChargingStatus]
    WC_CHARGE_SCHEDULE_CHARGING_STATUS_CHARGE_BLOCKED: _ClassVar[WCChargeScheduleChargingStatus]
    WC_CHARGE_SCHEDULE_CHARGING_STATUS_DELAYED_CHARGE_BLOCKED: _ClassVar[WCChargeScheduleChargingStatus]
    WC_CHARGE_SCHEDULE_CHARGING_STATUS_CHARGE_ALLOWED: _ClassVar[WCChargeScheduleChargingStatus]
    WC_CHARGE_SCHEDULE_CHARGING_STATUS_DELAYED_CHARGE_ALLOWED: _ClassVar[WCChargeScheduleChargingStatus]
    WC_CHARGE_SCHEDULE_CHARGING_STATUS_VEHICLE_OVERRIDDEN: _ClassVar[WCChargeScheduleChargingStatus]

class WCOcppStatus(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    WC_OCPP_STATUS_INVALID: _ClassVar[WCOcppStatus]
    WC_OCPP_STATUS_UNCONFIGURED: _ClassVar[WCOcppStatus]
    WC_OCPP_STATUS_INCOMPLETE_CONFIGURATION: _ClassVar[WCOcppStatus]
    WC_OCPP_STATUS_CONFIGURED_DISABLED: _ClassVar[WCOcppStatus]
    WC_OCPP_STATUS_CONFIGURED_ENABLED: _ClassVar[WCOcppStatus]
    WC_OCPP_STATUS_CONFIGURED_ENABLED_CONNECTED: _ClassVar[WCOcppStatus]
    WC_OCPP_STATUS_CONFIGURED_ENABLED_INVALID_CONFIGURATION: _ClassVar[WCOcppStatus]

class WCEvseNotReadyReason(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    WC_EVSE_NOT_READY_REASON_INVALID: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_COLD_LOAD_PICKUP: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_HANDLE_BUTTON: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_SESSION_AUTH: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_FAULT_NO_CHARGE: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_FAULT_STARTUP: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_GMI_NO_CHARGE: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_PILOT_NOT_CONN: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_CONFIG_NOT_RECV: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_LOAD_SHARE_NO_CHARGE: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_OCPP_NO_CHARGE: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_ACCESS_CONTROL_LIST: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_PAY_PER_USE: _ClassVar[WCEvseNotReadyReason]
    WC_EVSE_NOT_READY_REASON_THIRD_PARTY_VEHICLE: _ClassVar[WCEvseNotReadyReason]

class WCPowershareSessionState(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    WC_POWERSHARE_SESSION_STATE_INVALID: _ClassVar[WCPowershareSessionState]
    WC_POWERSHARE_SESSION_STATE_NONE: _ClassVar[WCPowershareSessionState]
    WC_POWERSHARE_SESSION_STATE_IN_PROGRESS: _ClassVar[WCPowershareSessionState]

class WCDryContactControlState(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    WC_DRY_CONTACT_CONTROL_STATE_INVALID: _ClassVar[WCDryContactControlState]
    WC_DRY_CONTACT_CONTROL_STATE_INACTIVE: _ClassVar[WCDryContactControlState]
    WC_DRY_CONTACT_CONTROL_STATE_ACTIVE: _ClassVar[WCDryContactControlState]

class WCSmartChargingReason(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    WC_SMART_CHARGING_REASON_INVALID: _ClassVar[WCSmartChargingReason]
    WC_SMART_CHARGING_REASON_DISABLED_BY_SCHEDULE: _ClassVar[WCSmartChargingReason]
    WC_SMART_CHARGING_REASON_ENABLED_BY_SCHEDULE: _ClassVar[WCSmartChargingReason]
    WC_SMART_CHARGING_REASON_EXPLICITLY_STOPPED: _ClassVar[WCSmartChargingReason]
    WC_SMART_CHARGING_REASON_EXPLICITLY_STARTED: _ClassVar[WCSmartChargingReason]
    WC_SMART_CHARGING_REASON_SMART_CHARGING_ALLOWED: _ClassVar[WCSmartChargingReason]
    WC_SMART_CHARGING_REASON_SMART_CHARGING_DISALLOWED: _ClassVar[WCSmartChargingReason]
    WC_SMART_CHARGING_REASON_SMART_CHARGING_TARGET_POWER: _ClassVar[WCSmartChargingReason]
    WC_SMART_CHARGING_REASON_SMART_CHARGING_LOW_VOLTAGE: _ClassVar[WCSmartChargingReason]
    WC_SMART_CHARGING_REASON_SMART_CHARGING_TARGET_POWER_BELOW_MINIMUM: _ClassVar[WCSmartChargingReason]

class AuthorizedKeyType(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    AUTHORIZED_KEY_TYPE_INVALID: _ClassVar[AuthorizedKeyType]
    AUTHORIZED_KEY_TYPE_RSA: _ClassVar[AuthorizedKeyType]
    AUTHORIZED_KEY_TYPE_ECC: _ClassVar[AuthorizedKeyType]

class AuthorizationRole(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    AUTHORIZATION_ROLE_INVALID: _ClassVar[AuthorizationRole]
    AUTHORIZATION_ROLE_CUSTOMER: _ClassVar[AuthorizationRole]
    AUTHORIZATION_ROLE_VEHICLE: _ClassVar[AuthorizationRole]

class AuthorizedState(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    AUTHORIZED_STATE_INVALID: _ClassVar[AuthorizedState]
    AUTHORIZED_STATE_PENDING_VERIFICATION: _ClassVar[AuthorizedState]
    AUTHORIZED_STATE_PENDING_VERIFICATION_TIMEOUT: _ClassVar[AuthorizedState]
    AUTHORIZED_STATE_VERIFIED: _ClassVar[AuthorizedState]
    AUTHORIZED_STATE_REMOVED: _ClassVar[AuthorizedState]

class AuthorizedVerificationType(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    AUTHORIZED_VERIFICATION_TYPE_INVALID: _ClassVar[AuthorizedVerificationType]
    AUTHORIZED_VERIFICATION_TYPE_PRESENCE_PROOF: _ClassVar[AuthorizedVerificationType]
    AUTHORIZED_VERIFICATION_TYPE_BLE: _ClassVar[AuthorizedVerificationType]
    AUTHORIZED_VERIFICATION_TYPE_SIGNED: _ClassVar[AuthorizedVerificationType]
    AUTHORIZED_VERIFICATION_TYPE_HERMES_COMMAND: _ClassVar[AuthorizedVerificationType]

class FileStoreAPIDomain(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    FILE_STORE_API_DOMAIN_INVALID: _ClassVar[FileStoreAPIDomain]
    FILE_STORE_API_DOMAIN_CONFIG_JSON: _ClassVar[FileStoreAPIDomain]
    FILE_STORE_API_DOMAIN_GRID_CODE_REGIONS_CSV: _ClassVar[FileStoreAPIDomain]
    FILE_STORE_API_DOMAIN_CERTIFIED_INSTALLERS_CSV: _ClassVar[FileStoreAPIDomain]
    FILE_STORE_API_DOMAIN_SUPERCHARGER_FILES: _ClassVar[FileStoreAPIDomain]
    FILE_STORE_API_DOMAIN_OPTICASTER_FILES: _ClassVar[FileStoreAPIDomain]
    FILE_STORE_API_DOMAIN_WALLBOX_CONFIG: _ClassVar[FileStoreAPIDomain]
    FILE_STORE_API_DOMAIN_OCPP_CSMS_ROOT_CA: _ClassVar[FileStoreAPIDomain]
DOMAIN_BROADCAST: Domain
DOMAIN_VEHICLE_SECURITY: Domain
DOMAIN_INFOTAINMENT: Domain
DOMAIN_AUTHD: Domain
DOMAIN_ENERGY_DEVICE: Domain
DOMAIN_ENERGY_DEVICE_AUTH: Domain
FLAGS_NONE: Flags
MESSAGEFAULT_ERROR_NONE: MessageFault_E
MESSAGEFAULT_ERROR_BUSY: MessageFault_E
MESSAGEFAULT_ERROR_TIMEOUT: MessageFault_E
MESSAGEFAULT_ERROR_UNKNOWN_KEY_ID: MessageFault_E
MESSAGEFAULT_ERROR_INACTIVE_KEY: MessageFault_E
MESSAGEFAULT_ERROR_INVALID_SIGNATURE: MessageFault_E
MESSAGEFAULT_ERROR_INVALID_TOKEN_OR_COUNTER: MessageFault_E
MESSAGEFAULT_ERROR_INSUFFICIENT_PRIVILEGES: MessageFault_E
MESSAGEFAULT_ERROR_INVALID_DOMAINS: MessageFault_E
MESSAGEFAULT_ERROR_INVALID_COMMAND: MessageFault_E
MESSAGEFAULT_ERROR_DECODING: MessageFault_E
MESSAGEFAULT_ERROR_INTERNAL: MessageFault_E
MESSAGEFAULT_ERROR_WRONG_PERSONALIZATION: MessageFault_E
MESSAGEFAULT_ERROR_BAD_PARAMETER: MessageFault_E
MESSAGEFAULT_ERROR_KEYCHAIN_IS_FULL: MessageFault_E
MESSAGEFAULT_ERROR_INCORRECT_EPOCH: MessageFault_E
MESSAGEFAULT_ERROR_IV_INCORRECT_LENGTH: MessageFault_E
MESSAGEFAULT_ERROR_TIME_EXPIRED: MessageFault_E
MESSAGEFAULT_ERROR_NOT_PROVISIONED_WITH_IDENTITY: MessageFault_E
MESSAGEFAULT_ERROR_COULD_NOT_HASH_METADATA: MessageFault_E
MESSAGEFAULT_ERROR_TIME_TO_LIVE_TOO_LONG: MessageFault_E
MESSAGEFAULT_ERROR_REMOTE_ACCESS_DISABLED: MessageFault_E
MESSAGEFAULT_ERROR_REMOTE_SERVICE_REQUEST_NOT_SUPPORTED: MessageFault_E
SIGNATURE_TYPE_AES_GCM: SignatureType
SIGNATURE_TYPE_ECDSA: SignatureType
SIGNATURE_TYPE_PRESENT_KEY: SignatureType
SIGNATURE_TYPE_AES_GCM_TOKEN: SignatureType
SIGNATURE_TYPE_ECDSA_PERSONALIZED: SignatureType
SIGNATURE_TYPE_AES_GCM_PERSONALIZED: SignatureType
SIGNATURE_TYPE_HMAC: SignatureType
SIGNATURE_TYPE_RSA: SignatureType
SIGNATURE_TYPE_HMAC_PERSONALIZED: SignatureType
SIGNATURE_TYPE_AES_GCM_RESPONSE: SignatureType
TAG_SIGNATURE_TYPE: Tag
TAG_DOMAIN: Tag
TAG_PERSONALIZATION: Tag
TAG_EPOCH: Tag
TAG_EXPIRES_AT: Tag
TAG_COUNTER: Tag
TAG_CHALLENGE: Tag
TAG_FLAGS: Tag
TAG_REQUEST_HASH: Tag
TAG_FAULT: Tag
TAG_END: Tag
EXTERNAL_AUTH_TYPE_INVALID: ExternalAuthType
EXTERNAL_AUTH_TYPE_PRESENCE: ExternalAuthType
EXTERNAL_AUTH_TYPE_MTLS: ExternalAuthType
EXTERNAL_AUTH_TYPE_HERMES_COMMAND: ExternalAuthType
DELIVERY_CHANNEL_INVALID: DeliveryChannel
DELIVERY_CHANNEL_LOCAL_HTTPS: DeliveryChannel
DELIVERY_CHANNEL_HERMES_COMMAND: DeliveryChannel
DELIVERY_CHANNEL_BLE: DeliveryChannel
LOCAL_PARTICIPANT_INVALID: LocalParticipant
LOCAL_PARTICIPANT_INSTALLER: LocalParticipant
LOCAL_PARTICIPANT_CUSTOMER: LocalParticipant
TESLA_SERVICE_INVALID: TeslaService
TESLA_SERVICE_COMMAND: TeslaService
AUTHORIZED_CLIENT_TYPE_INVALID: AuthorizedClientType
AUTHORIZED_CLIENT_TYPE_CUSTOMER_MOBILE_APP: AuthorizedClientType
AUTHORIZED_CLIENT_TYPE_VEHICLE: AuthorizedClientType
WIFI_NETWORK_SECURITY_TYPE_INVALID: WifiNetworkSecurityType
WIFI_NETWORK_SECURITY_TYPE_NONE: WifiNetworkSecurityType
WIFI_NETWORK_SECURITY_TYPE_DYNAMIC_WEP: WifiNetworkSecurityType
WIFI_NETWORK_SECURITY_TYPE_WPA2_PERSONAL: WifiNetworkSecurityType
WIFI_NETWORK_SECURITY_TYPE_WPA2_ENTERPRISE: WifiNetworkSecurityType
NETWORK_DEVICE_STATE_INVALID: NetworkDeviceState
NETWORK_DEVICE_STATE_UNMANAGED: NetworkDeviceState
NETWORK_DEVICE_STATE_UNAVAILABLE: NetworkDeviceState
NETWORK_DEVICE_STATE_IDLE: NetworkDeviceState
NETWORK_DEVICE_STATE_ASSOCIATION: NetworkDeviceState
NETWORK_DEVICE_STATE_CONFIGURATION: NetworkDeviceState
NETWORK_DEVICE_STATE_READY: NetworkDeviceState
NETWORK_DEVICE_STATE_DISCONNECT: NetworkDeviceState
NETWORK_DEVICE_STATE_FAILURE: NetworkDeviceState
NETWORK_DEVICE_STATE_REASON_INVALID: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_NONE: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_CONFIG_FAILED: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_DHCP_FAILED: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_IP_ADDRESS_DUPLICATE: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_IP_CONFIG_EXPIRED: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_IP_CONFIG_UNAVAILABLE: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_IP_METHOD_UNSUPPORTED: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_NEW_ACTIVATION: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_NO_SECRETS: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_PPP_FAILED: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_SSID_NOT_FOUND: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_SIM_PIN_INCORRECT: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_SUPPLICANT_FAILED: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_REMOVED: NetworkDeviceStateReason
NETWORK_DEVICE_STATE_REASON_MODEM_FAILED: NetworkDeviceStateReason
ENERGY_ACCUMULATION_TYPE_INVALID: EnergyAccumulationType
ENERGY_ACCUMULATION_TYPE_LIFETIME: EnergyAccumulationType
ENERGY_ACCUMULATION_TYPE_TODAY: EnergyAccumulationType
ENERGY_ACCUMULATION_TYPE_SESSION: EnergyAccumulationType
WC_FAULT_STATUS_STATE_INVALID: WCFaultStatusState
WC_FAULT_STATUS_STATE_STARTUP: WCFaultStatusState
WC_FAULT_STATUS_STATE_READY: WCFaultStatusState
WC_FAULT_STATUS_STATE_CRITICAL_FAULT: WCFaultStatusState
WC_FAULT_STATUS_STATE_NON_CRITICAL_FAULT: WCFaultStatusState
WC_FAULT_STATUS_STATE_RETRY_PENDING: WCFaultStatusState
WC_FAULT_STATUS_STATE_LOCKOUT: WCFaultStatusState
WC_FAULT_STATUS_STATE_FOLDBACK: WCFaultStatusState
WC_FAULT_STATUS_STATE_CHARGING: WCFaultStatusState
WC_FAULT_STATUS_STATE_CONFIGURATION_REQUIRED: WCFaultStatusState
WC_CHARGE_SCHEDULE_CHARGING_STATUS_INVALID: WCChargeScheduleChargingStatus
WC_CHARGE_SCHEDULE_CHARGING_STATUS_UNCONFIGURED_DISABLED: WCChargeScheduleChargingStatus
WC_CHARGE_SCHEDULE_CHARGING_STATUS_CHARGE_BLOCKED: WCChargeScheduleChargingStatus
WC_CHARGE_SCHEDULE_CHARGING_STATUS_DELAYED_CHARGE_BLOCKED: WCChargeScheduleChargingStatus
WC_CHARGE_SCHEDULE_CHARGING_STATUS_CHARGE_ALLOWED: WCChargeScheduleChargingStatus
WC_CHARGE_SCHEDULE_CHARGING_STATUS_DELAYED_CHARGE_ALLOWED: WCChargeScheduleChargingStatus
WC_CHARGE_SCHEDULE_CHARGING_STATUS_VEHICLE_OVERRIDDEN: WCChargeScheduleChargingStatus
WC_OCPP_STATUS_INVALID: WCOcppStatus
WC_OCPP_STATUS_UNCONFIGURED: WCOcppStatus
WC_OCPP_STATUS_INCOMPLETE_CONFIGURATION: WCOcppStatus
WC_OCPP_STATUS_CONFIGURED_DISABLED: WCOcppStatus
WC_OCPP_STATUS_CONFIGURED_ENABLED: WCOcppStatus
WC_OCPP_STATUS_CONFIGURED_ENABLED_CONNECTED: WCOcppStatus
WC_OCPP_STATUS_CONFIGURED_ENABLED_INVALID_CONFIGURATION: WCOcppStatus
WC_EVSE_NOT_READY_REASON_INVALID: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_COLD_LOAD_PICKUP: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_HANDLE_BUTTON: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_SESSION_AUTH: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_FAULT_NO_CHARGE: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_FAULT_STARTUP: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_GMI_NO_CHARGE: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_PILOT_NOT_CONN: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_CONFIG_NOT_RECV: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_LOAD_SHARE_NO_CHARGE: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_OCPP_NO_CHARGE: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_ACCESS_CONTROL_LIST: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_PAY_PER_USE: WCEvseNotReadyReason
WC_EVSE_NOT_READY_REASON_THIRD_PARTY_VEHICLE: WCEvseNotReadyReason
WC_POWERSHARE_SESSION_STATE_INVALID: WCPowershareSessionState
WC_POWERSHARE_SESSION_STATE_NONE: WCPowershareSessionState
WC_POWERSHARE_SESSION_STATE_IN_PROGRESS: WCPowershareSessionState
WC_DRY_CONTACT_CONTROL_STATE_INVALID: WCDryContactControlState
WC_DRY_CONTACT_CONTROL_STATE_INACTIVE: WCDryContactControlState
WC_DRY_CONTACT_CONTROL_STATE_ACTIVE: WCDryContactControlState
WC_SMART_CHARGING_REASON_INVALID: WCSmartChargingReason
WC_SMART_CHARGING_REASON_DISABLED_BY_SCHEDULE: WCSmartChargingReason
WC_SMART_CHARGING_REASON_ENABLED_BY_SCHEDULE: WCSmartChargingReason
WC_SMART_CHARGING_REASON_EXPLICITLY_STOPPED: WCSmartChargingReason
WC_SMART_CHARGING_REASON_EXPLICITLY_STARTED: WCSmartChargingReason
WC_SMART_CHARGING_REASON_SMART_CHARGING_ALLOWED: WCSmartChargingReason
WC_SMART_CHARGING_REASON_SMART_CHARGING_DISALLOWED: WCSmartChargingReason
WC_SMART_CHARGING_REASON_SMART_CHARGING_TARGET_POWER: WCSmartChargingReason
WC_SMART_CHARGING_REASON_SMART_CHARGING_LOW_VOLTAGE: WCSmartChargingReason
WC_SMART_CHARGING_REASON_SMART_CHARGING_TARGET_POWER_BELOW_MINIMUM: WCSmartChargingReason
AUTHORIZED_KEY_TYPE_INVALID: AuthorizedKeyType
AUTHORIZED_KEY_TYPE_RSA: AuthorizedKeyType
AUTHORIZED_KEY_TYPE_ECC: AuthorizedKeyType
AUTHORIZATION_ROLE_INVALID: AuthorizationRole
AUTHORIZATION_ROLE_CUSTOMER: AuthorizationRole
AUTHORIZATION_ROLE_VEHICLE: AuthorizationRole
AUTHORIZED_STATE_INVALID: AuthorizedState
AUTHORIZED_STATE_PENDING_VERIFICATION: AuthorizedState
AUTHORIZED_STATE_PENDING_VERIFICATION_TIMEOUT: AuthorizedState
AUTHORIZED_STATE_VERIFIED: AuthorizedState
AUTHORIZED_STATE_REMOVED: AuthorizedState
AUTHORIZED_VERIFICATION_TYPE_INVALID: AuthorizedVerificationType
AUTHORIZED_VERIFICATION_TYPE_PRESENCE_PROOF: AuthorizedVerificationType
AUTHORIZED_VERIFICATION_TYPE_BLE: AuthorizedVerificationType
AUTHORIZED_VERIFICATION_TYPE_SIGNED: AuthorizedVerificationType
AUTHORIZED_VERIFICATION_TYPE_HERMES_COMMAND: AuthorizedVerificationType
FILE_STORE_API_DOMAIN_INVALID: FileStoreAPIDomain
FILE_STORE_API_DOMAIN_CONFIG_JSON: FileStoreAPIDomain
FILE_STORE_API_DOMAIN_GRID_CODE_REGIONS_CSV: FileStoreAPIDomain
FILE_STORE_API_DOMAIN_CERTIFIED_INSTALLERS_CSV: FileStoreAPIDomain
FILE_STORE_API_DOMAIN_SUPERCHARGER_FILES: FileStoreAPIDomain
FILE_STORE_API_DOMAIN_OPTICASTER_FILES: FileStoreAPIDomain
FILE_STORE_API_DOMAIN_WALLBOX_CONFIG: FileStoreAPIDomain
FILE_STORE_API_DOMAIN_OCPP_CSMS_ROOT_CA: FileStoreAPIDomain

class Destination(_message.Message):
    __slots__ = ("domain", "routing_address")
    DOMAIN_FIELD_NUMBER: _ClassVar[int]
    ROUTING_ADDRESS_FIELD_NUMBER: _ClassVar[int]
    domain: Domain
    routing_address: bytes
    def __init__(self, domain: _Optional[_Union[Domain, str]] = ..., routing_address: _Optional[bytes] = ...) -> None: ...

class MessageStatus(_message.Message):
    __slots__ = ("message_fault",)
    MESSAGE_FAULT_FIELD_NUMBER: _ClassVar[int]
    message_fault: MessageFault_E
    def __init__(self, message_fault: _Optional[_Union[MessageFault_E, str]] = ...) -> None: ...

class KeyIdentity(_message.Message):
    __slots__ = ("public_key", "handle")
    PUBLIC_KEY_FIELD_NUMBER: _ClassVar[int]
    HANDLE_FIELD_NUMBER: _ClassVar[int]
    public_key: bytes
    handle: int
    def __init__(self, public_key: _Optional[bytes] = ..., handle: _Optional[int] = ...) -> None: ...

class RsaSignatureData(_message.Message):
    __slots__ = ("expires_at", "signature")
    EXPIRES_AT_FIELD_NUMBER: _ClassVar[int]
    SIGNATURE_FIELD_NUMBER: _ClassVar[int]
    expires_at: int
    signature: bytes
    def __init__(self, expires_at: _Optional[int] = ..., signature: _Optional[bytes] = ...) -> None: ...

class SignatureData(_message.Message):
    __slots__ = ("signer_identity", "rsa_data")
    SIGNER_IDENTITY_FIELD_NUMBER: _ClassVar[int]
    RSA_DATA_FIELD_NUMBER: _ClassVar[int]
    signer_identity: KeyIdentity
    rsa_data: RsaSignatureData
    def __init__(self, signer_identity: _Optional[_Union[KeyIdentity, _Mapping]] = ..., rsa_data: _Optional[_Union[RsaSignatureData, _Mapping]] = ...) -> None: ...

class RoutableMessage(_message.Message):
    __slots__ = ("to_destination", "from_destination", "protobuf_message_as_bytes", "signature_data", "signed_message_status", "request_uuid", "uuid", "flags")
    TO_DESTINATION_FIELD_NUMBER: _ClassVar[int]
    FROM_DESTINATION_FIELD_NUMBER: _ClassVar[int]
    PROTOBUF_MESSAGE_AS_BYTES_FIELD_NUMBER: _ClassVar[int]
    SIGNATURE_DATA_FIELD_NUMBER: _ClassVar[int]
    SIGNED_MESSAGE_STATUS_FIELD_NUMBER: _ClassVar[int]
    REQUEST_UUID_FIELD_NUMBER: _ClassVar[int]
    UUID_FIELD_NUMBER: _ClassVar[int]
    FLAGS_FIELD_NUMBER: _ClassVar[int]
    to_destination: Destination
    from_destination: Destination
    protobuf_message_as_bytes: bytes
    signature_data: SignatureData
    signed_message_status: MessageStatus
    request_uuid: bytes
    uuid: bytes
    flags: Flags
    def __init__(self, to_destination: _Optional[_Union[Destination, _Mapping]] = ..., from_destination: _Optional[_Union[Destination, _Mapping]] = ..., protobuf_message_as_bytes: _Optional[bytes] = ..., signature_data: _Optional[_Union[SignatureData, _Mapping]] = ..., signed_message_status: _Optional[_Union[MessageStatus, _Mapping]] = ..., request_uuid: _Optional[bytes] = ..., uuid: _Optional[bytes] = ..., flags: _Optional[_Union[Flags, str]] = ...) -> None: ...

class AuthEnvelope(_message.Message):
    __slots__ = ("payload", "externalAuth")
    PAYLOAD_FIELD_NUMBER: _ClassVar[int]
    EXTERNALAUTH_FIELD_NUMBER: _ClassVar[int]
    payload: bytes
    externalAuth: ExternalAuth
    def __init__(self, payload: _Optional[bytes] = ..., externalAuth: _Optional[_Union[ExternalAuth, _Mapping]] = ...) -> None: ...

class ExternalAuth(_message.Message):
    __slots__ = ("type",)
    TYPE_FIELD_NUMBER: _ClassVar[int]
    type: ExternalAuthType
    def __init__(self, type: _Optional[_Union[ExternalAuthType, str]] = ...) -> None: ...

class Message(_message.Message):
    __slots__ = ("message", "tail")
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    TAIL_FIELD_NUMBER: _ClassVar[int]
    message: MessageEnvelope
    tail: Tail
    def __init__(self, message: _Optional[_Union[MessageEnvelope, _Mapping]] = ..., tail: _Optional[_Union[Tail, _Mapping]] = ...) -> None: ...

class MessageEnvelope(_message.Message):
    __slots__ = ("deliveryChannel", "sender", "recipient", "common", "teg", "wc", "neuriometer", "energysitenet", "authorization", "filestore", "graphql")
    DELIVERYCHANNEL_FIELD_NUMBER: _ClassVar[int]
    SENDER_FIELD_NUMBER: _ClassVar[int]
    RECIPIENT_FIELD_NUMBER: _ClassVar[int]
    COMMON_FIELD_NUMBER: _ClassVar[int]
    TEG_FIELD_NUMBER: _ClassVar[int]
    WC_FIELD_NUMBER: _ClassVar[int]
    NEURIOMETER_FIELD_NUMBER: _ClassVar[int]
    ENERGYSITENET_FIELD_NUMBER: _ClassVar[int]
    AUTHORIZATION_FIELD_NUMBER: _ClassVar[int]
    FILESTORE_FIELD_NUMBER: _ClassVar[int]
    GRAPHQL_FIELD_NUMBER: _ClassVar[int]
    deliveryChannel: DeliveryChannel
    sender: Participant
    recipient: Participant
    common: CommonMessages
    teg: TEGMessages
    wc: WCMessages
    neuriometer: NeurioMeterMessages
    energysitenet: EnergySiteNetMessages
    authorization: AuthorizationMessages
    filestore: FileStoreMessages
    graphql: GraphQLMessages
    def __init__(self, deliveryChannel: _Optional[_Union[DeliveryChannel, str]] = ..., sender: _Optional[_Union[Participant, _Mapping]] = ..., recipient: _Optional[_Union[Participant, _Mapping]] = ..., common: _Optional[_Union[CommonMessages, _Mapping]] = ..., teg: _Optional[_Union[TEGMessages, _Mapping]] = ..., wc: _Optional[_Union[WCMessages, _Mapping]] = ..., neuriometer: _Optional[_Union[NeurioMeterMessages, _Mapping]] = ..., energysitenet: _Optional[_Union[EnergySiteNetMessages, _Mapping]] = ..., authorization: _Optional[_Union[AuthorizationMessages, _Mapping]] = ..., filestore: _Optional[_Union[FileStoreMessages, _Mapping]] = ..., graphql: _Optional[_Union[GraphQLMessages, _Mapping]] = ...) -> None: ...

class Participant(_message.Message):
    __slots__ = ("din", "teslaService", "local", "authorizedClient")
    DIN_FIELD_NUMBER: _ClassVar[int]
    TESLASERVICE_FIELD_NUMBER: _ClassVar[int]
    LOCAL_FIELD_NUMBER: _ClassVar[int]
    AUTHORIZEDCLIENT_FIELD_NUMBER: _ClassVar[int]
    din: str
    teslaService: int
    local: int
    authorizedClient: int
    def __init__(self, din: _Optional[str] = ..., teslaService: _Optional[int] = ..., local: _Optional[int] = ..., authorizedClient: _Optional[int] = ...) -> None: ...

class Tail(_message.Message):
    __slots__ = ("value",)
    VALUE_FIELD_NUMBER: _ClassVar[int]
    value: int
    def __init__(self, value: _Optional[int] = ...) -> None: ...

class CommonMessages(_message.Message):
    __slots__ = ("error_response", "get_system_info_request", "get_system_info_response", "get_networking_status_request", "get_networking_status_response", "wifi_scan_request", "wifi_scan_response", "check_for_update_request", "check_for_update_response", "get_cellular_info_request", "get_cellular_info_response", "check_internet_request", "check_internet_response")
    ERROR_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    GET_SYSTEM_INFO_REQUEST_FIELD_NUMBER: _ClassVar[int]
    GET_SYSTEM_INFO_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    GET_NETWORKING_STATUS_REQUEST_FIELD_NUMBER: _ClassVar[int]
    GET_NETWORKING_STATUS_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    WIFI_SCAN_REQUEST_FIELD_NUMBER: _ClassVar[int]
    WIFI_SCAN_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    CHECK_FOR_UPDATE_REQUEST_FIELD_NUMBER: _ClassVar[int]
    CHECK_FOR_UPDATE_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    GET_CELLULAR_INFO_REQUEST_FIELD_NUMBER: _ClassVar[int]
    GET_CELLULAR_INFO_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    CHECK_INTERNET_REQUEST_FIELD_NUMBER: _ClassVar[int]
    CHECK_INTERNET_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    error_response: CommonAPIErrorResponse
    get_system_info_request: CommonAPIGetSystemInfoRequest
    get_system_info_response: CommonAPIGetSystemInfoResponse
    get_networking_status_request: CommonAPIGetNetworkingStatusRequest
    get_networking_status_response: CommonAPIGetNetworkingStatusResponse
    wifi_scan_request: CommonAPIWifiScanRequest
    wifi_scan_response: CommonAPIWifiScanResponse
    check_for_update_request: CommonAPICheckForUpdateRequest
    check_for_update_response: CommonAPICheckForUpdateResponse
    get_cellular_info_request: CommonAPIGetCellularInfoRequest
    get_cellular_info_response: CommonAPIGetCellularInfoResponse
    check_internet_request: CommonAPICheckInternetRequest
    check_internet_response: CommonAPICheckInternetResponse
    def __init__(self, error_response: _Optional[_Union[CommonAPIErrorResponse, _Mapping]] = ..., get_system_info_request: _Optional[_Union[CommonAPIGetSystemInfoRequest, _Mapping]] = ..., get_system_info_response: _Optional[_Union[CommonAPIGetSystemInfoResponse, _Mapping]] = ..., get_networking_status_request: _Optional[_Union[CommonAPIGetNetworkingStatusRequest, _Mapping]] = ..., get_networking_status_response: _Optional[_Union[CommonAPIGetNetworkingStatusResponse, _Mapping]] = ..., wifi_scan_request: _Optional[_Union[CommonAPIWifiScanRequest, _Mapping]] = ..., wifi_scan_response: _Optional[_Union[CommonAPIWifiScanResponse, _Mapping]] = ..., check_for_update_request: _Optional[_Union[CommonAPICheckForUpdateRequest, _Mapping]] = ..., check_for_update_response: _Optional[_Union[CommonAPICheckForUpdateResponse, _Mapping]] = ..., get_cellular_info_request: _Optional[_Union[CommonAPIGetCellularInfoRequest, _Mapping]] = ..., get_cellular_info_response: _Optional[_Union[CommonAPIGetCellularInfoResponse, _Mapping]] = ..., check_internet_request: _Optional[_Union[CommonAPICheckInternetRequest, _Mapping]] = ..., check_internet_response: _Optional[_Union[CommonAPICheckInternetResponse, _Mapping]] = ...) -> None: ...

class CommonAPIErrorResponse(_message.Message):
    __slots__ = ("status",)
    STATUS_FIELD_NUMBER: _ClassVar[int]
    status: CommandStatus
    def __init__(self, status: _Optional[_Union[CommandStatus, _Mapping]] = ...) -> None: ...

class CommandStatus(_message.Message):
    __slots__ = ("code", "message")
    CODE_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    code: int
    message: str
    def __init__(self, code: _Optional[int] = ..., message: _Optional[str] = ...) -> None: ...

class CommonAPIGetSystemInfoRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class CommonAPIGetSystemInfoResponse(_message.Message):
    __slots__ = ("gateway", "din", "version", "system_update", "device_type", "wireless", "installed_firmware_signature", "offline_firmware_signature")
    GATEWAY_FIELD_NUMBER: _ClassVar[int]
    DIN_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    SYSTEM_UPDATE_FIELD_NUMBER: _ClassVar[int]
    DEVICE_TYPE_FIELD_NUMBER: _ClassVar[int]
    WIRELESS_FIELD_NUMBER: _ClassVar[int]
    INSTALLED_FIRMWARE_SIGNATURE_FIELD_NUMBER: _ClassVar[int]
    OFFLINE_FIRMWARE_SIGNATURE_FIELD_NUMBER: _ClassVar[int]
    gateway: EcuId
    din: str
    version: FirmwareVersion
    system_update: SystemUpdate
    device_type: int
    wireless: RadioDevices
    installed_firmware_signature: bytes
    offline_firmware_signature: bytes
    def __init__(self, gateway: _Optional[_Union[EcuId, _Mapping]] = ..., din: _Optional[str] = ..., version: _Optional[_Union[FirmwareVersion, _Mapping]] = ..., system_update: _Optional[_Union[SystemUpdate, _Mapping]] = ..., device_type: _Optional[int] = ..., wireless: _Optional[_Union[RadioDevices, _Mapping]] = ..., installed_firmware_signature: _Optional[bytes] = ..., offline_firmware_signature: _Optional[bytes] = ...) -> None: ...

class EcuId(_message.Message):
    __slots__ = ("part_number", "serial_number")
    PART_NUMBER_FIELD_NUMBER: _ClassVar[int]
    SERIAL_NUMBER_FIELD_NUMBER: _ClassVar[int]
    part_number: str
    serial_number: str
    def __init__(self, part_number: _Optional[str] = ..., serial_number: _Optional[str] = ...) -> None: ...

class FirmwareVersion(_message.Message):
    __slots__ = ("text", "githash")
    TEXT_FIELD_NUMBER: _ClassVar[int]
    GITHASH_FIELD_NUMBER: _ClassVar[int]
    text: str
    githash: bytes
    def __init__(self, text: _Optional[str] = ..., githash: _Optional[bytes] = ...) -> None: ...

class SystemUpdate(_message.Message):
    __slots__ = ("handshake_result", "update_status", "server_staged_version", "total_bytes", "bytes_offset", "estimated_bytes_per_second", "last_handshake_timestamp", "last_update_result", "server_staged_packages", "is_sideloading")
    HANDSHAKE_RESULT_FIELD_NUMBER: _ClassVar[int]
    UPDATE_STATUS_FIELD_NUMBER: _ClassVar[int]
    SERVER_STAGED_VERSION_FIELD_NUMBER: _ClassVar[int]
    TOTAL_BYTES_FIELD_NUMBER: _ClassVar[int]
    BYTES_OFFSET_FIELD_NUMBER: _ClassVar[int]
    ESTIMATED_BYTES_PER_SECOND_FIELD_NUMBER: _ClassVar[int]
    LAST_HANDSHAKE_TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    LAST_UPDATE_RESULT_FIELD_NUMBER: _ClassVar[int]
    SERVER_STAGED_PACKAGES_FIELD_NUMBER: _ClassVar[int]
    IS_SIDELOADING_FIELD_NUMBER: _ClassVar[int]
    handshake_result: int
    update_status: int
    server_staged_version: FirmwareVersion
    total_bytes: int
    bytes_offset: int
    estimated_bytes_per_second: int
    last_handshake_timestamp: int
    last_update_result: int
    server_staged_packages: _containers.RepeatedCompositeFieldContainer[ServerStagedPackage]
    is_sideloading: bool
    def __init__(self, handshake_result: _Optional[int] = ..., update_status: _Optional[int] = ..., server_staged_version: _Optional[_Union[FirmwareVersion, _Mapping]] = ..., total_bytes: _Optional[int] = ..., bytes_offset: _Optional[int] = ..., estimated_bytes_per_second: _Optional[int] = ..., last_handshake_timestamp: _Optional[int] = ..., last_update_result: _Optional[int] = ..., server_staged_packages: _Optional[_Iterable[_Union[ServerStagedPackage, _Mapping]]] = ..., is_sideloading: bool = ...) -> None: ...

class ServerStagedPackage(_message.Message):
    __slots__ = ("download_url", "package_id", "package_signature", "server_staged_version")
    DOWNLOAD_URL_FIELD_NUMBER: _ClassVar[int]
    PACKAGE_ID_FIELD_NUMBER: _ClassVar[int]
    PACKAGE_SIGNATURE_FIELD_NUMBER: _ClassVar[int]
    SERVER_STAGED_VERSION_FIELD_NUMBER: _ClassVar[int]
    download_url: str
    package_id: int
    package_signature: bytes
    server_staged_version: FirmwareVersion
    def __init__(self, download_url: _Optional[str] = ..., package_id: _Optional[int] = ..., package_signature: _Optional[bytes] = ..., server_staged_version: _Optional[_Union[FirmwareVersion, _Mapping]] = ...) -> None: ...

class RadioDevices(_message.Message):
    __slots__ = ("device",)
    DEVICE_FIELD_NUMBER: _ClassVar[int]
    device: _containers.RepeatedCompositeFieldContainer[RadioDevice]
    def __init__(self, device: _Optional[_Iterable[_Union[RadioDevice, _Mapping]]] = ...) -> None: ...

class RadioDevice(_message.Message):
    __slots__ = ("company", "model", "fcc_id", "ic")
    COMPANY_FIELD_NUMBER: _ClassVar[int]
    MODEL_FIELD_NUMBER: _ClassVar[int]
    FCC_ID_FIELD_NUMBER: _ClassVar[int]
    IC_FIELD_NUMBER: _ClassVar[int]
    company: _wrappers_pb2.StringValue
    model: _wrappers_pb2.StringValue
    fcc_id: _wrappers_pb2.StringValue
    ic: _wrappers_pb2.StringValue
    def __init__(self, company: _Optional[_Union[_wrappers_pb2.StringValue, _Mapping]] = ..., model: _Optional[_Union[_wrappers_pb2.StringValue, _Mapping]] = ..., fcc_id: _Optional[_Union[_wrappers_pb2.StringValue, _Mapping]] = ..., ic: _Optional[_Union[_wrappers_pb2.StringValue, _Mapping]] = ...) -> None: ...

class CommonAPIGetNetworkingStatusRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class CommonAPIGetNetworkingStatusResponse(_message.Message):
    __slots__ = ("wifi_config", "wifi", "eth", "gsm")
    WIFI_CONFIG_FIELD_NUMBER: _ClassVar[int]
    WIFI_FIELD_NUMBER: _ClassVar[int]
    ETH_FIELD_NUMBER: _ClassVar[int]
    GSM_FIELD_NUMBER: _ClassVar[int]
    wifi_config: WifiConfig
    wifi: NetworkInterface
    eth: NetworkInterface
    gsm: NetworkInterface
    def __init__(self, wifi_config: _Optional[_Union[WifiConfig, _Mapping]] = ..., wifi: _Optional[_Union[NetworkInterface, _Mapping]] = ..., eth: _Optional[_Union[NetworkInterface, _Mapping]] = ..., gsm: _Optional[_Union[NetworkInterface, _Mapping]] = ...) -> None: ...

class WifiConfig(_message.Message):
    __slots__ = ("ssid", "security_type")
    SSID_FIELD_NUMBER: _ClassVar[int]
    SECURITY_TYPE_FIELD_NUMBER: _ClassVar[int]
    ssid: str
    security_type: WifiNetworkSecurityType
    def __init__(self, ssid: _Optional[str] = ..., security_type: _Optional[_Union[WifiNetworkSecurityType, str]] = ...) -> None: ...

class NetworkInterface(_message.Message):
    __slots__ = ("mac_address", "enabled", "active_route", "ipv4_config", "connectivity_status", "device_state", "device_state_reason")
    MAC_ADDRESS_FIELD_NUMBER: _ClassVar[int]
    ENABLED_FIELD_NUMBER: _ClassVar[int]
    ACTIVE_ROUTE_FIELD_NUMBER: _ClassVar[int]
    IPV4_CONFIG_FIELD_NUMBER: _ClassVar[int]
    CONNECTIVITY_STATUS_FIELD_NUMBER: _ClassVar[int]
    DEVICE_STATE_FIELD_NUMBER: _ClassVar[int]
    DEVICE_STATE_REASON_FIELD_NUMBER: _ClassVar[int]
    mac_address: bytes
    enabled: bool
    active_route: bool
    ipv4_config: NetworkInterfaceIPv4Config
    connectivity_status: NetworkConnectivityStatus
    device_state: NetworkDeviceState
    device_state_reason: NetworkDeviceStateReason
    def __init__(self, mac_address: _Optional[bytes] = ..., enabled: bool = ..., active_route: bool = ..., ipv4_config: _Optional[_Union[NetworkInterfaceIPv4Config, _Mapping]] = ..., connectivity_status: _Optional[_Union[NetworkConnectivityStatus, _Mapping]] = ..., device_state: _Optional[_Union[NetworkDeviceState, str]] = ..., device_state_reason: _Optional[_Union[NetworkDeviceStateReason, str]] = ...) -> None: ...

class NetworkInterfaceIPv4Config(_message.Message):
    __slots__ = ("dhcp_enabled", "address", "subnet_mask", "gateway", "dns")
    DHCP_ENABLED_FIELD_NUMBER: _ClassVar[int]
    ADDRESS_FIELD_NUMBER: _ClassVar[int]
    SUBNET_MASK_FIELD_NUMBER: _ClassVar[int]
    GATEWAY_FIELD_NUMBER: _ClassVar[int]
    DNS_FIELD_NUMBER: _ClassVar[int]
    dhcp_enabled: bool
    address: int
    subnet_mask: int
    gateway: int
    dns: _containers.RepeatedScalarFieldContainer[int]
    def __init__(self, dhcp_enabled: bool = ..., address: _Optional[int] = ..., subnet_mask: _Optional[int] = ..., gateway: _Optional[int] = ..., dns: _Optional[_Iterable[int]] = ...) -> None: ...

class NetworkConnectivityStatus(_message.Message):
    __slots__ = ("connected_physical", "connected_internet", "connected_tesla", "rssi", "snr")
    CONNECTED_PHYSICAL_FIELD_NUMBER: _ClassVar[int]
    CONNECTED_INTERNET_FIELD_NUMBER: _ClassVar[int]
    CONNECTED_TESLA_FIELD_NUMBER: _ClassVar[int]
    RSSI_FIELD_NUMBER: _ClassVar[int]
    SNR_FIELD_NUMBER: _ClassVar[int]
    connected_physical: bool
    connected_internet: bool
    connected_tesla: bool
    rssi: Rssi
    snr: _wrappers_pb2.Int32Value
    def __init__(self, connected_physical: bool = ..., connected_internet: bool = ..., connected_tesla: bool = ..., rssi: _Optional[_Union[Rssi, _Mapping]] = ..., snr: _Optional[_Union[_wrappers_pb2.Int32Value, _Mapping]] = ...) -> None: ...

class Rssi(_message.Message):
    __slots__ = ("value", "signal_strength_percent")
    VALUE_FIELD_NUMBER: _ClassVar[int]
    SIGNAL_STRENGTH_PERCENT_FIELD_NUMBER: _ClassVar[int]
    value: int
    signal_strength_percent: _wrappers_pb2.UInt32Value
    def __init__(self, value: _Optional[int] = ..., signal_strength_percent: _Optional[_Union[_wrappers_pb2.UInt32Value, _Mapping]] = ...) -> None: ...

class CommonAPICheckInternetRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class CommonAPICheckInternetResponse(_message.Message):
    __slots__ = ("wifi", "eth", "gsm")
    WIFI_FIELD_NUMBER: _ClassVar[int]
    ETH_FIELD_NUMBER: _ClassVar[int]
    GSM_FIELD_NUMBER: _ClassVar[int]
    wifi: NetworkInterface
    eth: NetworkInterface
    gsm: NetworkInterface
    def __init__(self, wifi: _Optional[_Union[NetworkInterface, _Mapping]] = ..., eth: _Optional[_Union[NetworkInterface, _Mapping]] = ..., gsm: _Optional[_Union[NetworkInterface, _Mapping]] = ...) -> None: ...

class CommonAPICheckForUpdateRequest(_message.Message):
    __slots__ = ("download_if_available",)
    DOWNLOAD_IF_AVAILABLE_FIELD_NUMBER: _ClassVar[int]
    download_if_available: bool
    def __init__(self, download_if_available: bool = ...) -> None: ...

class CommonAPICheckForUpdateResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class CommonAPIWifiScanRequest(_message.Message):
    __slots__ = ("max_scan_duration_s", "desired_security_types", "maximum_total_aps")
    MAX_SCAN_DURATION_S_FIELD_NUMBER: _ClassVar[int]
    DESIRED_SECURITY_TYPES_FIELD_NUMBER: _ClassVar[int]
    MAXIMUM_TOTAL_APS_FIELD_NUMBER: _ClassVar[int]
    max_scan_duration_s: int
    desired_security_types: _containers.RepeatedScalarFieldContainer[WifiNetworkSecurityType]
    maximum_total_aps: int
    def __init__(self, max_scan_duration_s: _Optional[int] = ..., desired_security_types: _Optional[_Iterable[_Union[WifiNetworkSecurityType, str]]] = ..., maximum_total_aps: _Optional[int] = ...) -> None: ...

class CommonAPIWifiScanResponse(_message.Message):
    __slots__ = ("wifi_networks",)
    WIFI_NETWORKS_FIELD_NUMBER: _ClassVar[int]
    wifi_networks: _containers.RepeatedCompositeFieldContainer[WifiNetwork]
    def __init__(self, wifi_networks: _Optional[_Iterable[_Union[WifiNetwork, _Mapping]]] = ...) -> None: ...

class WifiNetwork(_message.Message):
    __slots__ = ("ssid", "rssiValue", "rssi", "securityType")
    SSID_FIELD_NUMBER: _ClassVar[int]
    RSSIVALUE_FIELD_NUMBER: _ClassVar[int]
    RSSI_FIELD_NUMBER: _ClassVar[int]
    SECURITYTYPE_FIELD_NUMBER: _ClassVar[int]
    ssid: str
    rssiValue: int
    rssi: Rssi
    securityType: WifiNetworkSecurityType
    def __init__(self, ssid: _Optional[str] = ..., rssiValue: _Optional[int] = ..., rssi: _Optional[_Union[Rssi, _Mapping]] = ..., securityType: _Optional[_Union[WifiNetworkSecurityType, str]] = ...) -> None: ...

class CommonAPIGetCellularInfoRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class CommonAPIGetCellularInfoResponse(_message.Message):
    __slots__ = ("eid", "supported_profiles")
    EID_FIELD_NUMBER: _ClassVar[int]
    SUPPORTED_PROFILES_FIELD_NUMBER: _ClassVar[int]
    eid: CellularEID
    supported_profiles: _containers.RepeatedScalarFieldContainer[int]
    def __init__(self, eid: _Optional[_Union[CellularEID, _Mapping]] = ..., supported_profiles: _Optional[_Iterable[int]] = ...) -> None: ...

class CellularEID(_message.Message):
    __slots__ = ("value",)
    VALUE_FIELD_NUMBER: _ClassVar[int]
    value: str
    def __init__(self, value: _Optional[str] = ...) -> None: ...

class ControlEventSchedulingInfo(_message.Message):
    __slots__ = ("start_time", "duration_seconds", "priority")
    START_TIME_FIELD_NUMBER: _ClassVar[int]
    DURATION_SECONDS_FIELD_NUMBER: _ClassVar[int]
    PRIORITY_FIELD_NUMBER: _ClassVar[int]
    start_time: _timestamp_pb2.Timestamp
    duration_seconds: int
    priority: int
    def __init__(self, start_time: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ..., duration_seconds: _Optional[int] = ..., priority: _Optional[int] = ...) -> None: ...

class TEGAPISetIslandModeRequest(_message.Message):
    __slots__ = ("mode", "force")
    MODE_FIELD_NUMBER: _ClassVar[int]
    FORCE_FIELD_NUMBER: _ClassVar[int]
    mode: int
    force: bool
    def __init__(self, mode: _Optional[int] = ..., force: bool = ...) -> None: ...

class TEGAPISetIslandModeResponse(_message.Message):
    __slots__ = ("result",)
    RESULT_FIELD_NUMBER: _ClassVar[int]
    result: int
    def __init__(self, result: _Optional[int] = ...) -> None: ...

class TEGAPITriggerIslandingBlackStartRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class TEGAPITriggerIslandingBlackStartResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class TEGAPIDispatchBatteryPowerRequest(_message.Message):
    __slots__ = ("resume_device_mode", "real_power")
    class ResumeDeviceOperatingMode(_message.Message):
        __slots__ = ()
        def __init__(self) -> None: ...
    class RealPowerCommand(_message.Message):
        __slots__ = ("power_watts", "duration_seconds")
        POWER_WATTS_FIELD_NUMBER: _ClassVar[int]
        DURATION_SECONDS_FIELD_NUMBER: _ClassVar[int]
        power_watts: float
        duration_seconds: int
        def __init__(self, power_watts: _Optional[float] = ..., duration_seconds: _Optional[int] = ...) -> None: ...
    RESUME_DEVICE_MODE_FIELD_NUMBER: _ClassVar[int]
    REAL_POWER_FIELD_NUMBER: _ClassVar[int]
    resume_device_mode: TEGAPIDispatchBatteryPowerRequest.ResumeDeviceOperatingMode
    real_power: TEGAPIDispatchBatteryPowerRequest.RealPowerCommand
    def __init__(self, resume_device_mode: _Optional[_Union[TEGAPIDispatchBatteryPowerRequest.ResumeDeviceOperatingMode, _Mapping]] = ..., real_power: _Optional[_Union[TEGAPIDispatchBatteryPowerRequest.RealPowerCommand, _Mapping]] = ...) -> None: ...

class TEGAPIDispatchBatteryPowerResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class TEGAPIScheduleManualBackupEventRequest(_message.Message):
    __slots__ = ("scheduling_info",)
    SCHEDULING_INFO_FIELD_NUMBER: _ClassVar[int]
    scheduling_info: ControlEventSchedulingInfo
    def __init__(self, scheduling_info: _Optional[_Union[ControlEventSchedulingInfo, _Mapping]] = ...) -> None: ...

class TEGAPIScheduleManualBackupEventResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class TEGAPICancelManualBackupEventRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class TEGAPICancelManualBackupEventResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class TEGAPIGetBackupEventsRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class TEGAPIGetBackupEventsResponse(_message.Message):
    __slots__ = ("manual_backup_event", "backup_events")
    MANUAL_BACKUP_EVENT_FIELD_NUMBER: _ClassVar[int]
    BACKUP_EVENTS_FIELD_NUMBER: _ClassVar[int]
    manual_backup_event: ManualBackupEvent
    backup_events: _containers.RepeatedCompositeFieldContainer[BackupEvent]
    def __init__(self, manual_backup_event: _Optional[_Union[ManualBackupEvent, _Mapping]] = ..., backup_events: _Optional[_Iterable[_Union[BackupEvent, _Mapping]]] = ...) -> None: ...

class ManualBackupEvent(_message.Message):
    __slots__ = ("scheduling_info",)
    SCHEDULING_INFO_FIELD_NUMBER: _ClassVar[int]
    scheduling_info: ControlEventSchedulingInfo
    def __init__(self, scheduling_info: _Optional[_Union[ControlEventSchedulingInfo, _Mapping]] = ...) -> None: ...

class BackupEvent(_message.Message):
    __slots__ = ("id", "name", "scheduling_info")
    ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    SCHEDULING_INFO_FIELD_NUMBER: _ClassVar[int]
    id: str
    name: str
    scheduling_info: ControlEventSchedulingInfo
    def __init__(self, id: _Optional[str] = ..., name: _Optional[str] = ..., scheduling_info: _Optional[_Union[ControlEventSchedulingInfo, _Mapping]] = ...) -> None: ...

class TEGAPIDelayBatteryCalibrationRequest(_message.Message):
    __slots__ = ("delay_hours",)
    DELAY_HOURS_FIELD_NUMBER: _ClassVar[int]
    delay_hours: int
    def __init__(self, delay_hours: _Optional[int] = ...) -> None: ...

class TEGAPIDelayBatteryCalibrationResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class TEGAPIGetDelayBatteryCalibrationStatusRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class TEGAPIGetDelayBatteryCalibrationStatusResponse(_message.Message):
    __slots__ = ("calibration_delays_left", "calibration_delay_remaining_seconds", "max_calibration_delays")
    CALIBRATION_DELAYS_LEFT_FIELD_NUMBER: _ClassVar[int]
    CALIBRATION_DELAY_REMAINING_SECONDS_FIELD_NUMBER: _ClassVar[int]
    MAX_CALIBRATION_DELAYS_FIELD_NUMBER: _ClassVar[int]
    calibration_delays_left: int
    calibration_delay_remaining_seconds: int
    max_calibration_delays: int
    def __init__(self, calibration_delays_left: _Optional[int] = ..., calibration_delay_remaining_seconds: _Optional[int] = ..., max_calibration_delays: _Optional[int] = ...) -> None: ...

class ControllableDeviceProgram_Key(_message.Message):
    __slots__ = ("device_id", "priority")
    class Priority(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        PRIORITY_INVALID: _ClassVar[ControllableDeviceProgram_Key.Priority]
        PRIORITY_CUSTOMER_DEFAULT: _ClassVar[ControllableDeviceProgram_Key.Priority]
        PRIORITY_CUSTOMER_AUTOMATIC: _ClassVar[ControllableDeviceProgram_Key.Priority]
        PRIORITY_CUSTOMER_OVERRIDE: _ClassVar[ControllableDeviceProgram_Key.Priority]
    PRIORITY_INVALID: ControllableDeviceProgram_Key.Priority
    PRIORITY_CUSTOMER_DEFAULT: ControllableDeviceProgram_Key.Priority
    PRIORITY_CUSTOMER_AUTOMATIC: ControllableDeviceProgram_Key.Priority
    PRIORITY_CUSTOMER_OVERRIDE: ControllableDeviceProgram_Key.Priority
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    PRIORITY_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    priority: ControllableDeviceProgram_Key.Priority
    def __init__(self, device_id: _Optional[str] = ..., priority: _Optional[_Union[ControllableDeviceProgram_Key.Priority, str]] = ...) -> None: ...

class ControllableDeviceProgram_Settings(_message.Message):
    __slots__ = ("contactor_state",)
    class ContactorState(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        CONTACTOR_STATE_INVALID: _ClassVar[ControllableDeviceProgram_Settings.ContactorState]
        CONTACTOR_STATE_OPEN: _ClassVar[ControllableDeviceProgram_Settings.ContactorState]
        CONTACTOR_STATE_CLOSED: _ClassVar[ControllableDeviceProgram_Settings.ContactorState]
    CONTACTOR_STATE_INVALID: ControllableDeviceProgram_Settings.ContactorState
    CONTACTOR_STATE_OPEN: ControllableDeviceProgram_Settings.ContactorState
    CONTACTOR_STATE_CLOSED: ControllableDeviceProgram_Settings.ContactorState
    CONTACTOR_STATE_FIELD_NUMBER: _ClassVar[int]
    contactor_state: ControllableDeviceProgram_Settings.ContactorState
    def __init__(self, contactor_state: _Optional[_Union[ControllableDeviceProgram_Settings.ContactorState, str]] = ...) -> None: ...

class ControllableDeviceProgram_Schedule_Boundary(_message.Message):
    __slots__ = ("static_condition", "timestamp", "islanding_state", "state_of_energy")
    class StaticCondition(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        STATIC_CONDITION_INVALID: _ClassVar[ControllableDeviceProgram_Schedule_Boundary.StaticCondition]
        STATIC_CONDITION_ALWAYS: _ClassVar[ControllableDeviceProgram_Schedule_Boundary.StaticCondition]
        STATIC_CONDITION_NEVER: _ClassVar[ControllableDeviceProgram_Schedule_Boundary.StaticCondition]
    STATIC_CONDITION_INVALID: ControllableDeviceProgram_Schedule_Boundary.StaticCondition
    STATIC_CONDITION_ALWAYS: ControllableDeviceProgram_Schedule_Boundary.StaticCondition
    STATIC_CONDITION_NEVER: ControllableDeviceProgram_Schedule_Boundary.StaticCondition
    class IslandingState(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        ISLANDING_STATE_INVALID: _ClassVar[ControllableDeviceProgram_Schedule_Boundary.IslandingState]
        ISLANDING_STATE_ON_GRID: _ClassVar[ControllableDeviceProgram_Schedule_Boundary.IslandingState]
        ISLANDING_STATE_OFF_GRID: _ClassVar[ControllableDeviceProgram_Schedule_Boundary.IslandingState]
    ISLANDING_STATE_INVALID: ControllableDeviceProgram_Schedule_Boundary.IslandingState
    ISLANDING_STATE_ON_GRID: ControllableDeviceProgram_Schedule_Boundary.IslandingState
    ISLANDING_STATE_OFF_GRID: ControllableDeviceProgram_Schedule_Boundary.IslandingState
    class StateOfEnergy(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        STATE_OF_ENERGY_INVALID: _ClassVar[ControllableDeviceProgram_Schedule_Boundary.StateOfEnergy]
        STATE_OF_ENERGY_ABOVE_BACKUP_RESERVE: _ClassVar[ControllableDeviceProgram_Schedule_Boundary.StateOfEnergy]
        STATE_OF_ENERGY_BELOW_BACKUP_RESERVE: _ClassVar[ControllableDeviceProgram_Schedule_Boundary.StateOfEnergy]
    STATE_OF_ENERGY_INVALID: ControllableDeviceProgram_Schedule_Boundary.StateOfEnergy
    STATE_OF_ENERGY_ABOVE_BACKUP_RESERVE: ControllableDeviceProgram_Schedule_Boundary.StateOfEnergy
    STATE_OF_ENERGY_BELOW_BACKUP_RESERVE: ControllableDeviceProgram_Schedule_Boundary.StateOfEnergy
    STATIC_CONDITION_FIELD_NUMBER: _ClassVar[int]
    TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    ISLANDING_STATE_FIELD_NUMBER: _ClassVar[int]
    STATE_OF_ENERGY_FIELD_NUMBER: _ClassVar[int]
    static_condition: ControllableDeviceProgram_Schedule_Boundary.StaticCondition
    timestamp: _timestamp_pb2.Timestamp
    islanding_state: ControllableDeviceProgram_Schedule_Boundary.IslandingState
    state_of_energy: ControllableDeviceProgram_Schedule_Boundary.StateOfEnergy
    def __init__(self, static_condition: _Optional[_Union[ControllableDeviceProgram_Schedule_Boundary.StaticCondition, str]] = ..., timestamp: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ..., islanding_state: _Optional[_Union[ControllableDeviceProgram_Schedule_Boundary.IslandingState, str]] = ..., state_of_energy: _Optional[_Union[ControllableDeviceProgram_Schedule_Boundary.StateOfEnergy, str]] = ...) -> None: ...

class ControllableDeviceProgram_Schedule(_message.Message):
    __slots__ = ("start", "end", "expiry")
    START_FIELD_NUMBER: _ClassVar[int]
    END_FIELD_NUMBER: _ClassVar[int]
    EXPIRY_FIELD_NUMBER: _ClassVar[int]
    start: ControllableDeviceProgram_Schedule_Boundary
    end: ControllableDeviceProgram_Schedule_Boundary
    expiry: ControllableDeviceProgram_Schedule_Boundary
    def __init__(self, start: _Optional[_Union[ControllableDeviceProgram_Schedule_Boundary, _Mapping]] = ..., end: _Optional[_Union[ControllableDeviceProgram_Schedule_Boundary, _Mapping]] = ..., expiry: _Optional[_Union[ControllableDeviceProgram_Schedule_Boundary, _Mapping]] = ...) -> None: ...

class ControllableDeviceProgram(_message.Message):
    __slots__ = ("key", "settings", "schedule")
    KEY_FIELD_NUMBER: _ClassVar[int]
    SETTINGS_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_FIELD_NUMBER: _ClassVar[int]
    key: ControllableDeviceProgram_Key
    settings: ControllableDeviceProgram_Settings
    schedule: ControllableDeviceProgram_Schedule
    def __init__(self, key: _Optional[_Union[ControllableDeviceProgram_Key, _Mapping]] = ..., settings: _Optional[_Union[ControllableDeviceProgram_Settings, _Mapping]] = ..., schedule: _Optional[_Union[ControllableDeviceProgram_Schedule, _Mapping]] = ...) -> None: ...

class TEGAPIGetControllableDeviceProgramsRequest(_message.Message):
    __slots__ = ("device_ids",)
    DEVICE_IDS_FIELD_NUMBER: _ClassVar[int]
    device_ids: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, device_ids: _Optional[_Iterable[str]] = ...) -> None: ...

class TEGAPIGetControllableDeviceProgramsResponse(_message.Message):
    __slots__ = ("active_programs", "inactive_programs")
    ACTIVE_PROGRAMS_FIELD_NUMBER: _ClassVar[int]
    INACTIVE_PROGRAMS_FIELD_NUMBER: _ClassVar[int]
    active_programs: _containers.RepeatedCompositeFieldContainer[ControllableDeviceProgram]
    inactive_programs: _containers.RepeatedCompositeFieldContainer[ControllableDeviceProgram]
    def __init__(self, active_programs: _Optional[_Iterable[_Union[ControllableDeviceProgram, _Mapping]]] = ..., inactive_programs: _Optional[_Iterable[_Union[ControllableDeviceProgram, _Mapping]]] = ...) -> None: ...

class TEGMessages(_message.Message):
    __slots__ = ("setIslandModeRequest", "setIslandModeResponse", "triggerIslandingBlackStartRequest", "triggerIslandingBlackStartResponse", "dispatch_battery_power_request", "dispatch_battery_power_response", "schedule_manual_backup_event_request", "schedule_manual_backup_event_response", "cancel_manual_backup_event_request", "cancel_manual_backup_event_response", "get_backup_events_request", "get_backup_events_response", "delay_battery_calibration_request", "delay_battery_calibration_response", "get_delay_battery_calibration_status_request", "get_delay_battery_calibration_status_response", "get_controllable_device_programs_request", "get_controllable_device_programs_response")
    SETISLANDMODEREQUEST_FIELD_NUMBER: _ClassVar[int]
    SETISLANDMODERESPONSE_FIELD_NUMBER: _ClassVar[int]
    TRIGGERISLANDINGBLACKSTARTREQUEST_FIELD_NUMBER: _ClassVar[int]
    TRIGGERISLANDINGBLACKSTARTRESPONSE_FIELD_NUMBER: _ClassVar[int]
    DISPATCH_BATTERY_POWER_REQUEST_FIELD_NUMBER: _ClassVar[int]
    DISPATCH_BATTERY_POWER_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_MANUAL_BACKUP_EVENT_REQUEST_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_MANUAL_BACKUP_EVENT_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    CANCEL_MANUAL_BACKUP_EVENT_REQUEST_FIELD_NUMBER: _ClassVar[int]
    CANCEL_MANUAL_BACKUP_EVENT_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    GET_BACKUP_EVENTS_REQUEST_FIELD_NUMBER: _ClassVar[int]
    GET_BACKUP_EVENTS_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    DELAY_BATTERY_CALIBRATION_REQUEST_FIELD_NUMBER: _ClassVar[int]
    DELAY_BATTERY_CALIBRATION_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    GET_DELAY_BATTERY_CALIBRATION_STATUS_REQUEST_FIELD_NUMBER: _ClassVar[int]
    GET_DELAY_BATTERY_CALIBRATION_STATUS_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    GET_CONTROLLABLE_DEVICE_PROGRAMS_REQUEST_FIELD_NUMBER: _ClassVar[int]
    GET_CONTROLLABLE_DEVICE_PROGRAMS_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    setIslandModeRequest: TEGAPISetIslandModeRequest
    setIslandModeResponse: TEGAPISetIslandModeResponse
    triggerIslandingBlackStartRequest: TEGAPITriggerIslandingBlackStartRequest
    triggerIslandingBlackStartResponse: TEGAPITriggerIslandingBlackStartResponse
    dispatch_battery_power_request: TEGAPIDispatchBatteryPowerRequest
    dispatch_battery_power_response: TEGAPIDispatchBatteryPowerResponse
    schedule_manual_backup_event_request: TEGAPIScheduleManualBackupEventRequest
    schedule_manual_backup_event_response: TEGAPIScheduleManualBackupEventResponse
    cancel_manual_backup_event_request: TEGAPICancelManualBackupEventRequest
    cancel_manual_backup_event_response: TEGAPICancelManualBackupEventResponse
    get_backup_events_request: TEGAPIGetBackupEventsRequest
    get_backup_events_response: TEGAPIGetBackupEventsResponse
    delay_battery_calibration_request: TEGAPIDelayBatteryCalibrationRequest
    delay_battery_calibration_response: TEGAPIDelayBatteryCalibrationResponse
    get_delay_battery_calibration_status_request: TEGAPIGetDelayBatteryCalibrationStatusRequest
    get_delay_battery_calibration_status_response: TEGAPIGetDelayBatteryCalibrationStatusResponse
    get_controllable_device_programs_request: TEGAPIGetControllableDeviceProgramsRequest
    get_controllable_device_programs_response: TEGAPIGetControllableDeviceProgramsResponse
    def __init__(self, setIslandModeRequest: _Optional[_Union[TEGAPISetIslandModeRequest, _Mapping]] = ..., setIslandModeResponse: _Optional[_Union[TEGAPISetIslandModeResponse, _Mapping]] = ..., triggerIslandingBlackStartRequest: _Optional[_Union[TEGAPITriggerIslandingBlackStartRequest, _Mapping]] = ..., triggerIslandingBlackStartResponse: _Optional[_Union[TEGAPITriggerIslandingBlackStartResponse, _Mapping]] = ..., dispatch_battery_power_request: _Optional[_Union[TEGAPIDispatchBatteryPowerRequest, _Mapping]] = ..., dispatch_battery_power_response: _Optional[_Union[TEGAPIDispatchBatteryPowerResponse, _Mapping]] = ..., schedule_manual_backup_event_request: _Optional[_Union[TEGAPIScheduleManualBackupEventRequest, _Mapping]] = ..., schedule_manual_backup_event_response: _Optional[_Union[TEGAPIScheduleManualBackupEventResponse, _Mapping]] = ..., cancel_manual_backup_event_request: _Optional[_Union[TEGAPICancelManualBackupEventRequest, _Mapping]] = ..., cancel_manual_backup_event_response: _Optional[_Union[TEGAPICancelManualBackupEventResponse, _Mapping]] = ..., get_backup_events_request: _Optional[_Union[TEGAPIGetBackupEventsRequest, _Mapping]] = ..., get_backup_events_response: _Optional[_Union[TEGAPIGetBackupEventsResponse, _Mapping]] = ..., delay_battery_calibration_request: _Optional[_Union[TEGAPIDelayBatteryCalibrationRequest, _Mapping]] = ..., delay_battery_calibration_response: _Optional[_Union[TEGAPIDelayBatteryCalibrationResponse, _Mapping]] = ..., get_delay_battery_calibration_status_request: _Optional[_Union[TEGAPIGetDelayBatteryCalibrationStatusRequest, _Mapping]] = ..., get_delay_battery_calibration_status_response: _Optional[_Union[TEGAPIGetDelayBatteryCalibrationStatusResponse, _Mapping]] = ..., get_controllable_device_programs_request: _Optional[_Union[TEGAPIGetControllableDeviceProgramsRequest, _Mapping]] = ..., get_controllable_device_programs_response: _Optional[_Union[TEGAPIGetControllableDeviceProgramsResponse, _Mapping]] = ...) -> None: ...

class WCMessages(_message.Message):
    __slots__ = ("get_vitals_request", "get_vitals_response", "get_lifetime_stats_request", "get_lifetime_stats_response")
    GET_VITALS_REQUEST_FIELD_NUMBER: _ClassVar[int]
    GET_VITALS_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    GET_LIFETIME_STATS_REQUEST_FIELD_NUMBER: _ClassVar[int]
    GET_LIFETIME_STATS_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    get_vitals_request: WCAPIGetVitalsRequest
    get_vitals_response: WCAPIGetVitalsResponse
    get_lifetime_stats_request: WCAPIGetLifetimeStatsRequest
    get_lifetime_stats_response: WCAPIGetLifetimeStatsResponse
    def __init__(self, get_vitals_request: _Optional[_Union[WCAPIGetVitalsRequest, _Mapping]] = ..., get_vitals_response: _Optional[_Union[WCAPIGetVitalsResponse, _Mapping]] = ..., get_lifetime_stats_request: _Optional[_Union[WCAPIGetLifetimeStatsRequest, _Mapping]] = ..., get_lifetime_stats_response: _Optional[_Union[WCAPIGetLifetimeStatsResponse, _Mapping]] = ...) -> None: ...

class WCAPIGetVitalsRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class WCAPIGetVitalsResponse(_message.Message):
    __slots__ = ("vitals",)
    VITALS_FIELD_NUMBER: _ClassVar[int]
    vitals: WCVitals
    def __init__(self, vitals: _Optional[_Union[WCVitals, _Mapping]] = ...) -> None: ...

class WCVitals(_message.Message):
    __slots__ = ("uptime_s", "alerts", "contactor_closed", "vehicle_connected", "pcba_temp_c", "handle_temp_c", "mcu_temp_c", "input_thermopile_v", "prox_v", "pilot_high_v", "pilot_low_v", "session_duration_s", "session_energy", "ac_measurement_grid", "ac_measurement_vehicle", "ground_resistance_ohms", "line1_earth_vrms", "neutral_earth_vrms", "fault_status", "recent_fault_status_latched_alerts", "vin", "instantaneous_power_watts", "scheduled_charging_status", "instantaneous_line_current", "ocpp_status", "evse_not_ready_reasons", "powershare_session_state", "dry_contact_control_state", "smart_charging_reason")
    UPTIME_S_FIELD_NUMBER: _ClassVar[int]
    ALERTS_FIELD_NUMBER: _ClassVar[int]
    CONTACTOR_CLOSED_FIELD_NUMBER: _ClassVar[int]
    VEHICLE_CONNECTED_FIELD_NUMBER: _ClassVar[int]
    PCBA_TEMP_C_FIELD_NUMBER: _ClassVar[int]
    HANDLE_TEMP_C_FIELD_NUMBER: _ClassVar[int]
    MCU_TEMP_C_FIELD_NUMBER: _ClassVar[int]
    INPUT_THERMOPILE_V_FIELD_NUMBER: _ClassVar[int]
    PROX_V_FIELD_NUMBER: _ClassVar[int]
    PILOT_HIGH_V_FIELD_NUMBER: _ClassVar[int]
    PILOT_LOW_V_FIELD_NUMBER: _ClassVar[int]
    SESSION_DURATION_S_FIELD_NUMBER: _ClassVar[int]
    SESSION_ENERGY_FIELD_NUMBER: _ClassVar[int]
    AC_MEASUREMENT_GRID_FIELD_NUMBER: _ClassVar[int]
    AC_MEASUREMENT_VEHICLE_FIELD_NUMBER: _ClassVar[int]
    GROUND_RESISTANCE_OHMS_FIELD_NUMBER: _ClassVar[int]
    LINE1_EARTH_VRMS_FIELD_NUMBER: _ClassVar[int]
    NEUTRAL_EARTH_VRMS_FIELD_NUMBER: _ClassVar[int]
    FAULT_STATUS_FIELD_NUMBER: _ClassVar[int]
    RECENT_FAULT_STATUS_LATCHED_ALERTS_FIELD_NUMBER: _ClassVar[int]
    VIN_FIELD_NUMBER: _ClassVar[int]
    INSTANTANEOUS_POWER_WATTS_FIELD_NUMBER: _ClassVar[int]
    SCHEDULED_CHARGING_STATUS_FIELD_NUMBER: _ClassVar[int]
    INSTANTANEOUS_LINE_CURRENT_FIELD_NUMBER: _ClassVar[int]
    OCPP_STATUS_FIELD_NUMBER: _ClassVar[int]
    EVSE_NOT_READY_REASONS_FIELD_NUMBER: _ClassVar[int]
    POWERSHARE_SESSION_STATE_FIELD_NUMBER: _ClassVar[int]
    DRY_CONTACT_CONTROL_STATE_FIELD_NUMBER: _ClassVar[int]
    SMART_CHARGING_REASON_FIELD_NUMBER: _ClassVar[int]
    uptime_s: int
    alerts: _containers.RepeatedScalarFieldContainer[int]
    contactor_closed: bool
    vehicle_connected: bool
    pcba_temp_c: float
    handle_temp_c: float
    mcu_temp_c: float
    input_thermopile_v: float
    prox_v: float
    pilot_high_v: float
    pilot_low_v: float
    session_duration_s: int
    session_energy: AccumulatedEnergy
    ac_measurement_grid: InstACMeasurement
    ac_measurement_vehicle: InstACMeasurement
    ground_resistance_ohms: float
    line1_earth_vrms: float
    neutral_earth_vrms: float
    fault_status: WCFaultStatusState
    recent_fault_status_latched_alerts: _containers.RepeatedCompositeFieldContainer[WCFaultStatusLatchedAlert]
    vin: VIN
    instantaneous_power_watts: _wrappers_pb2.FloatValue
    scheduled_charging_status: WCChargeScheduleChargingStatus
    instantaneous_line_current: _wrappers_pb2.FloatValue
    ocpp_status: WCOcppStatus
    evse_not_ready_reasons: _containers.RepeatedScalarFieldContainer[WCEvseNotReadyReason]
    powershare_session_state: WCPowershareSessionState
    dry_contact_control_state: WCDryContactControlState
    smart_charging_reason: WCSmartChargingReason
    def __init__(self, uptime_s: _Optional[int] = ..., alerts: _Optional[_Iterable[int]] = ..., contactor_closed: bool = ..., vehicle_connected: bool = ..., pcba_temp_c: _Optional[float] = ..., handle_temp_c: _Optional[float] = ..., mcu_temp_c: _Optional[float] = ..., input_thermopile_v: _Optional[float] = ..., prox_v: _Optional[float] = ..., pilot_high_v: _Optional[float] = ..., pilot_low_v: _Optional[float] = ..., session_duration_s: _Optional[int] = ..., session_energy: _Optional[_Union[AccumulatedEnergy, _Mapping]] = ..., ac_measurement_grid: _Optional[_Union[InstACMeasurement, _Mapping]] = ..., ac_measurement_vehicle: _Optional[_Union[InstACMeasurement, _Mapping]] = ..., ground_resistance_ohms: _Optional[float] = ..., line1_earth_vrms: _Optional[float] = ..., neutral_earth_vrms: _Optional[float] = ..., fault_status: _Optional[_Union[WCFaultStatusState, str]] = ..., recent_fault_status_latched_alerts: _Optional[_Iterable[_Union[WCFaultStatusLatchedAlert, _Mapping]]] = ..., vin: _Optional[_Union[VIN, _Mapping]] = ..., instantaneous_power_watts: _Optional[_Union[_wrappers_pb2.FloatValue, _Mapping]] = ..., scheduled_charging_status: _Optional[_Union[WCChargeScheduleChargingStatus, str]] = ..., instantaneous_line_current: _Optional[_Union[_wrappers_pb2.FloatValue, _Mapping]] = ..., ocpp_status: _Optional[_Union[WCOcppStatus, str]] = ..., evse_not_ready_reasons: _Optional[_Iterable[_Union[WCEvseNotReadyReason, str]]] = ..., powershare_session_state: _Optional[_Union[WCPowershareSessionState, str]] = ..., dry_contact_control_state: _Optional[_Union[WCDryContactControlState, str]] = ..., smart_charging_reason: _Optional[_Union[WCSmartChargingReason, str]] = ...) -> None: ...

class AccumulatedEnergy(_message.Message):
    __slots__ = ("energy_wh", "accumulation_type", "period_s")
    ENERGY_WH_FIELD_NUMBER: _ClassVar[int]
    ACCUMULATION_TYPE_FIELD_NUMBER: _ClassVar[int]
    PERIOD_S_FIELD_NUMBER: _ClassVar[int]
    energy_wh: float
    accumulation_type: EnergyAccumulationType
    period_s: _wrappers_pb2.UInt64Value
    def __init__(self, energy_wh: _Optional[float] = ..., accumulation_type: _Optional[_Union[EnergyAccumulationType, str]] = ..., period_s: _Optional[_Union[_wrappers_pb2.UInt64Value, _Mapping]] = ...) -> None: ...

class InstACMeasurement(_message.Message):
    __slots__ = ("voltage_vrms", "frequency_hz", "current_arms", "real_power_w", "reactive_power_var", "apparent_power_va")
    VOLTAGE_VRMS_FIELD_NUMBER: _ClassVar[int]
    FREQUENCY_HZ_FIELD_NUMBER: _ClassVar[int]
    CURRENT_ARMS_FIELD_NUMBER: _ClassVar[int]
    REAL_POWER_W_FIELD_NUMBER: _ClassVar[int]
    REACTIVE_POWER_VAR_FIELD_NUMBER: _ClassVar[int]
    APPARENT_POWER_VA_FIELD_NUMBER: _ClassVar[int]
    voltage_vrms: float
    frequency_hz: float
    current_arms: _wrappers_pb2.FloatValue
    real_power_w: _wrappers_pb2.FloatValue
    reactive_power_var: _wrappers_pb2.FloatValue
    apparent_power_va: _wrappers_pb2.FloatValue
    def __init__(self, voltage_vrms: _Optional[float] = ..., frequency_hz: _Optional[float] = ..., current_arms: _Optional[_Union[_wrappers_pb2.FloatValue, _Mapping]] = ..., real_power_w: _Optional[_Union[_wrappers_pb2.FloatValue, _Mapping]] = ..., reactive_power_var: _Optional[_Union[_wrappers_pb2.FloatValue, _Mapping]] = ..., apparent_power_va: _Optional[_Union[_wrappers_pb2.FloatValue, _Mapping]] = ...) -> None: ...

class WCFaultStatusLatchedAlert(_message.Message):
    __slots__ = ("alert_id", "alert_timestamp")
    ALERT_ID_FIELD_NUMBER: _ClassVar[int]
    ALERT_TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    alert_id: int
    alert_timestamp: _timestamp_pb2.Timestamp
    def __init__(self, alert_id: _Optional[int] = ..., alert_timestamp: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class VIN(_message.Message):
    __slots__ = ("value",)
    VALUE_FIELD_NUMBER: _ClassVar[int]
    value: str
    def __init__(self, value: _Optional[str] = ...) -> None: ...

class WCAPIGetLifetimeStatsRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class WCAPIGetLifetimeStatsResponse(_message.Message):
    __slots__ = ("lifetime_stats",)
    LIFETIME_STATS_FIELD_NUMBER: _ClassVar[int]
    lifetime_stats: WCLifetimeStats
    def __init__(self, lifetime_stats: _Optional[_Union[WCLifetimeStats, _Mapping]] = ...) -> None: ...

class WCLifetimeStats(_message.Message):
    __slots__ = ("uptime_s", "alert_count", "contactor_cycles", "contactor_cycles_loaded", "connector_cycles", "thermal_foldbacks", "avg_startup_temp_c", "charge_starts", "charging_time_s", "charging_energy")
    UPTIME_S_FIELD_NUMBER: _ClassVar[int]
    ALERT_COUNT_FIELD_NUMBER: _ClassVar[int]
    CONTACTOR_CYCLES_FIELD_NUMBER: _ClassVar[int]
    CONTACTOR_CYCLES_LOADED_FIELD_NUMBER: _ClassVar[int]
    CONNECTOR_CYCLES_FIELD_NUMBER: _ClassVar[int]
    THERMAL_FOLDBACKS_FIELD_NUMBER: _ClassVar[int]
    AVG_STARTUP_TEMP_C_FIELD_NUMBER: _ClassVar[int]
    CHARGE_STARTS_FIELD_NUMBER: _ClassVar[int]
    CHARGING_TIME_S_FIELD_NUMBER: _ClassVar[int]
    CHARGING_ENERGY_FIELD_NUMBER: _ClassVar[int]
    uptime_s: int
    alert_count: int
    contactor_cycles: int
    contactor_cycles_loaded: int
    connector_cycles: int
    thermal_foldbacks: int
    avg_startup_temp_c: float
    charge_starts: int
    charging_time_s: int
    charging_energy: AccumulatedEnergy
    def __init__(self, uptime_s: _Optional[int] = ..., alert_count: _Optional[int] = ..., contactor_cycles: _Optional[int] = ..., contactor_cycles_loaded: _Optional[int] = ..., connector_cycles: _Optional[int] = ..., thermal_foldbacks: _Optional[int] = ..., avg_startup_temp_c: _Optional[float] = ..., charge_starts: _Optional[int] = ..., charging_time_s: _Optional[int] = ..., charging_energy: _Optional[_Union[AccumulatedEnergy, _Mapping]] = ...) -> None: ...

class NeurioMeterMessages(_message.Message):
    __slots__ = ("placeholder",)
    PLACEHOLDER_FIELD_NUMBER: _ClassVar[int]
    placeholder: bytes
    def __init__(self, placeholder: _Optional[bytes] = ...) -> None: ...

class EnergySiteNetMessages(_message.Message):
    __slots__ = ("placeholder",)
    PLACEHOLDER_FIELD_NUMBER: _ClassVar[int]
    placeholder: bytes
    def __init__(self, placeholder: _Optional[bytes] = ...) -> None: ...

class AuthorizationMessages(_message.Message):
    __slots__ = ("add_authorized_client_request", "add_authorized_client_response", "remove_authorized_client_request", "remove_authorized_client_response", "list_authorized_clients_request", "list_authorized_clients_response", "configure_remote_service_request", "configure_remote_service_response")
    ADD_AUTHORIZED_CLIENT_REQUEST_FIELD_NUMBER: _ClassVar[int]
    ADD_AUTHORIZED_CLIENT_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    REMOVE_AUTHORIZED_CLIENT_REQUEST_FIELD_NUMBER: _ClassVar[int]
    REMOVE_AUTHORIZED_CLIENT_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    LIST_AUTHORIZED_CLIENTS_REQUEST_FIELD_NUMBER: _ClassVar[int]
    LIST_AUTHORIZED_CLIENTS_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    CONFIGURE_REMOTE_SERVICE_REQUEST_FIELD_NUMBER: _ClassVar[int]
    CONFIGURE_REMOTE_SERVICE_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    add_authorized_client_request: AuthorizationAPIAddAuthorizedClientRequest
    add_authorized_client_response: AuthorizationAPIAddAuthorizedClientResponse
    remove_authorized_client_request: AuthorizationAPIRemoveAuthorizedClientRequest
    remove_authorized_client_response: AuthorizationAPIRemoveAuthorizedClientResponse
    list_authorized_clients_request: AuthorizationAPIListAuthorizedClientsRequest
    list_authorized_clients_response: AuthorizationAPIListAuthorizedClientsResponse
    configure_remote_service_request: AuthorizationAPIConfigureRemoteServiceRequest
    configure_remote_service_response: AuthorizationAPIConfigureRemoteServiceResponse
    def __init__(self, add_authorized_client_request: _Optional[_Union[AuthorizationAPIAddAuthorizedClientRequest, _Mapping]] = ..., add_authorized_client_response: _Optional[_Union[AuthorizationAPIAddAuthorizedClientResponse, _Mapping]] = ..., remove_authorized_client_request: _Optional[_Union[AuthorizationAPIRemoveAuthorizedClientRequest, _Mapping]] = ..., remove_authorized_client_response: _Optional[_Union[AuthorizationAPIRemoveAuthorizedClientResponse, _Mapping]] = ..., list_authorized_clients_request: _Optional[_Union[AuthorizationAPIListAuthorizedClientsRequest, _Mapping]] = ..., list_authorized_clients_response: _Optional[_Union[AuthorizationAPIListAuthorizedClientsResponse, _Mapping]] = ..., configure_remote_service_request: _Optional[_Union[AuthorizationAPIConfigureRemoteServiceRequest, _Mapping]] = ..., configure_remote_service_response: _Optional[_Union[AuthorizationAPIConfigureRemoteServiceResponse, _Mapping]] = ...) -> None: ...

class AuthorizationRecord(_message.Message):
    __slots__ = ("type", "description", "key_type", "public_key", "roles", "state", "verification", "added_time", "identifier", "authorized_by_public_key")
    TYPE_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    KEY_TYPE_FIELD_NUMBER: _ClassVar[int]
    PUBLIC_KEY_FIELD_NUMBER: _ClassVar[int]
    ROLES_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    VERIFICATION_FIELD_NUMBER: _ClassVar[int]
    ADDED_TIME_FIELD_NUMBER: _ClassVar[int]
    IDENTIFIER_FIELD_NUMBER: _ClassVar[int]
    AUTHORIZED_BY_PUBLIC_KEY_FIELD_NUMBER: _ClassVar[int]
    type: AuthorizedClientType
    description: str
    key_type: AuthorizedKeyType
    public_key: bytes
    roles: _containers.RepeatedScalarFieldContainer[AuthorizationRole]
    state: AuthorizedState
    verification: AuthorizedVerificationType
    added_time: _timestamp_pb2.Timestamp
    identifier: str
    authorized_by_public_key: bytes
    def __init__(self, type: _Optional[_Union[AuthorizedClientType, str]] = ..., description: _Optional[str] = ..., key_type: _Optional[_Union[AuthorizedKeyType, str]] = ..., public_key: _Optional[bytes] = ..., roles: _Optional[_Iterable[_Union[AuthorizationRole, str]]] = ..., state: _Optional[_Union[AuthorizedState, str]] = ..., verification: _Optional[_Union[AuthorizedVerificationType, str]] = ..., added_time: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ..., identifier: _Optional[str] = ..., authorized_by_public_key: _Optional[bytes] = ...) -> None: ...

class AuthorizationAPIAddAuthorizedClientRequest(_message.Message):
    __slots__ = ("type", "description", "key_type", "public_key")
    TYPE_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    KEY_TYPE_FIELD_NUMBER: _ClassVar[int]
    PUBLIC_KEY_FIELD_NUMBER: _ClassVar[int]
    type: AuthorizedClientType
    description: str
    key_type: AuthorizedKeyType
    public_key: bytes
    def __init__(self, type: _Optional[_Union[AuthorizedClientType, str]] = ..., description: _Optional[str] = ..., key_type: _Optional[_Union[AuthorizedKeyType, str]] = ..., public_key: _Optional[bytes] = ...) -> None: ...

class AuthorizationAPIAddAuthorizedClientResponse(_message.Message):
    __slots__ = ("client",)
    CLIENT_FIELD_NUMBER: _ClassVar[int]
    client: AuthorizationRecord
    def __init__(self, client: _Optional[_Union[AuthorizationRecord, _Mapping]] = ...) -> None: ...

class AuthorizationAPIRemoveAuthorizedClientRequest(_message.Message):
    __slots__ = ("public_key",)
    PUBLIC_KEY_FIELD_NUMBER: _ClassVar[int]
    public_key: bytes
    def __init__(self, public_key: _Optional[bytes] = ...) -> None: ...

class AuthorizationAPIRemoveAuthorizedClientResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class AuthorizationAPIListAuthorizedClientsRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class AuthorizationAPIListAuthorizedClientsResponse(_message.Message):
    __slots__ = ("clients", "enable_line_switch_off")
    CLIENTS_FIELD_NUMBER: _ClassVar[int]
    ENABLE_LINE_SWITCH_OFF_FIELD_NUMBER: _ClassVar[int]
    clients: _containers.RepeatedCompositeFieldContainer[AuthorizationRecord]
    enable_line_switch_off: bool
    def __init__(self, clients: _Optional[_Iterable[_Union[AuthorizationRecord, _Mapping]]] = ..., enable_line_switch_off: bool = ...) -> None: ...

class AuthorizationAPIConfigureRemoteServiceRequest(_message.Message):
    __slots__ = ("duration_seconds", "session_id", "requester_email")
    DURATION_SECONDS_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    REQUESTER_EMAIL_FIELD_NUMBER: _ClassVar[int]
    duration_seconds: int
    session_id: str
    requester_email: str
    def __init__(self, duration_seconds: _Optional[int] = ..., session_id: _Optional[str] = ..., requester_email: _Optional[str] = ...) -> None: ...

class AuthorizationAPIConfigureRemoteServiceResponse(_message.Message):
    __slots__ = ("begin_time", "expiry_time")
    BEGIN_TIME_FIELD_NUMBER: _ClassVar[int]
    EXPIRY_TIME_FIELD_NUMBER: _ClassVar[int]
    begin_time: _timestamp_pb2.Timestamp
    expiry_time: _timestamp_pb2.Timestamp
    def __init__(self, begin_time: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ..., expiry_time: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class GraphQLMessages(_message.Message):
    __slots__ = ("query_request", "query_response")
    QUERY_REQUEST_FIELD_NUMBER: _ClassVar[int]
    QUERY_RESPONSE_FIELD_NUMBER: _ClassVar[int]
    query_request: GraphQLQueryRequest
    query_response: GraphQLQueryResponse
    def __init__(self, query_request: _Optional[_Union[GraphQLQueryRequest, _Mapping]] = ..., query_response: _Optional[_Union[GraphQLQueryResponse, _Mapping]] = ...) -> None: ...

class GraphQLQueryRequest(_message.Message):
    __slots__ = ("format", "query", "signature", "variables")
    FORMAT_FIELD_NUMBER: _ClassVar[int]
    QUERY_FIELD_NUMBER: _ClassVar[int]
    SIGNATURE_FIELD_NUMBER: _ClassVar[int]
    VARIABLES_FIELD_NUMBER: _ClassVar[int]
    format: int
    query: GraphQLQueryText
    signature: bytes
    variables: _wrappers_pb2.StringValue
    def __init__(self, format: _Optional[int] = ..., query: _Optional[_Union[GraphQLQueryText, _Mapping]] = ..., signature: _Optional[bytes] = ..., variables: _Optional[_Union[_wrappers_pb2.StringValue, _Mapping]] = ...) -> None: ...

class GraphQLQueryText(_message.Message):
    __slots__ = ("version", "text")
    VERSION_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    version: int
    text: str
    def __init__(self, version: _Optional[int] = ..., text: _Optional[str] = ...) -> None: ...

class GraphQLQueryResponse(_message.Message):
    __slots__ = ("status", "data", "errors")
    STATUS_FIELD_NUMBER: _ClassVar[int]
    DATA_FIELD_NUMBER: _ClassVar[int]
    ERRORS_FIELD_NUMBER: _ClassVar[int]
    status: int
    data: str
    errors: _containers.RepeatedCompositeFieldContainer[GraphQLError]
    def __init__(self, status: _Optional[int] = ..., data: _Optional[str] = ..., errors: _Optional[_Iterable[_Union[GraphQLError, _Mapping]]] = ...) -> None: ...

class GraphQLError(_message.Message):
    __slots__ = ("path", "code", "message")
    PATH_FIELD_NUMBER: _ClassVar[int]
    CODE_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    path: _containers.RepeatedScalarFieldContainer[str]
    code: int
    message: str
    def __init__(self, path: _Optional[_Iterable[str]] = ..., code: _Optional[int] = ..., message: _Optional[str] = ...) -> None: ...

class FileStoreMessages(_message.Message):
    __slots__ = ("readFileRequest", "readFileResponse", "forceWriteFileRequest", "forceWriteFileResponse", "updateFileRequest", "updateFileResponse")
    READFILEREQUEST_FIELD_NUMBER: _ClassVar[int]
    READFILERESPONSE_FIELD_NUMBER: _ClassVar[int]
    FORCEWRITEFILEREQUEST_FIELD_NUMBER: _ClassVar[int]
    FORCEWRITEFILERESPONSE_FIELD_NUMBER: _ClassVar[int]
    UPDATEFILEREQUEST_FIELD_NUMBER: _ClassVar[int]
    UPDATEFILERESPONSE_FIELD_NUMBER: _ClassVar[int]
    readFileRequest: FileStoreAPIReadFileRequest
    readFileResponse: FileStoreAPIReadFileResponse
    forceWriteFileRequest: FileStoreAPIForceWriteFileRequest
    forceWriteFileResponse: FileStoreAPIForceWriteFileResponse
    updateFileRequest: FileStoreAPIUpdateFileRequest
    updateFileResponse: FileStoreAPIUpdateFileResponse
    def __init__(self, readFileRequest: _Optional[_Union[FileStoreAPIReadFileRequest, _Mapping]] = ..., readFileResponse: _Optional[_Union[FileStoreAPIReadFileResponse, _Mapping]] = ..., forceWriteFileRequest: _Optional[_Union[FileStoreAPIForceWriteFileRequest, _Mapping]] = ..., forceWriteFileResponse: _Optional[_Union[FileStoreAPIForceWriteFileResponse, _Mapping]] = ..., updateFileRequest: _Optional[_Union[FileStoreAPIUpdateFileRequest, _Mapping]] = ..., updateFileResponse: _Optional[_Union[FileStoreAPIUpdateFileResponse, _Mapping]] = ...) -> None: ...

class FileStoreAPIFile(_message.Message):
    __slots__ = ("name", "blob")
    NAME_FIELD_NUMBER: _ClassVar[int]
    BLOB_FIELD_NUMBER: _ClassVar[int]
    name: str
    blob: bytes
    def __init__(self, name: _Optional[str] = ..., blob: _Optional[bytes] = ...) -> None: ...

class FileStoreAPIReadFileRequest(_message.Message):
    __slots__ = ("domain", "name", "ifDifferentHash")
    DOMAIN_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    IFDIFFERENTHASH_FIELD_NUMBER: _ClassVar[int]
    domain: FileStoreAPIDomain
    name: str
    ifDifferentHash: bytes
    def __init__(self, domain: _Optional[_Union[FileStoreAPIDomain, str]] = ..., name: _Optional[str] = ..., ifDifferentHash: _Optional[bytes] = ...) -> None: ...

class FileStoreAPIReadFileResponse(_message.Message):
    __slots__ = ("file", "hash")
    FILE_FIELD_NUMBER: _ClassVar[int]
    HASH_FIELD_NUMBER: _ClassVar[int]
    file: FileStoreAPIFile
    hash: bytes
    def __init__(self, file: _Optional[_Union[FileStoreAPIFile, _Mapping]] = ..., hash: _Optional[bytes] = ...) -> None: ...

class FileStoreAPIUpdateFileRequest(_message.Message):
    __slots__ = ("domain", "file", "hash")
    DOMAIN_FIELD_NUMBER: _ClassVar[int]
    FILE_FIELD_NUMBER: _ClassVar[int]
    HASH_FIELD_NUMBER: _ClassVar[int]
    domain: FileStoreAPIDomain
    file: FileStoreAPIFile
    hash: bytes
    def __init__(self, domain: _Optional[_Union[FileStoreAPIDomain, str]] = ..., file: _Optional[_Union[FileStoreAPIFile, _Mapping]] = ..., hash: _Optional[bytes] = ...) -> None: ...

class FileStoreAPIUpdateFileResponse(_message.Message):
    __slots__ = ("file", "hash")
    FILE_FIELD_NUMBER: _ClassVar[int]
    HASH_FIELD_NUMBER: _ClassVar[int]
    file: FileStoreAPIFile
    hash: bytes
    def __init__(self, file: _Optional[_Union[FileStoreAPIFile, _Mapping]] = ..., hash: _Optional[bytes] = ...) -> None: ...

class FileStoreAPIForceWriteFileRequest(_message.Message):
    __slots__ = ("domain", "file")
    DOMAIN_FIELD_NUMBER: _ClassVar[int]
    FILE_FIELD_NUMBER: _ClassVar[int]
    domain: FileStoreAPIDomain
    file: FileStoreAPIFile
    def __init__(self, domain: _Optional[_Union[FileStoreAPIDomain, str]] = ..., file: _Optional[_Union[FileStoreAPIFile, _Mapping]] = ...) -> None: ...

class FileStoreAPIForceWriteFileResponse(_message.Message):
    __slots__ = ("hash",)
    HASH_FIELD_NUMBER: _ClassVar[int]
    hash: bytes
    def __init__(self, hash: _Optional[bytes] = ...) -> None: ...
