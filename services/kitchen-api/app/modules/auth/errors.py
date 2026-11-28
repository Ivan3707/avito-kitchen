from app.core.errors import ServiceError


class InvalidVerificationError(ServiceError):
    pass


class AuthTechnicalError(ServiceError):
    pass


class EmailDeliveryError(Exception):
    pass


class InvalidAccessTokenError(Exception):
    pass


class JwtKeyConfigurationError(Exception):
    pass


class TokenIssuanceError(Exception):
    pass


class InvalidCredentialsError(ServiceError):
    pass


class InvalidRefreshTokenError(ServiceError):
    pass
