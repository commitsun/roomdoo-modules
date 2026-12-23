from pydantic import SecretStr

from .base import PmsBaseModel


class PmsLoginInput(PmsBaseModel):
    username: str
    password: SecretStr


class PmsMfaInput(PmsBaseModel):
    code: str
    remember: bool = False


class PmsPasswordRenewalInput(PmsBaseModel):
    newPassword: SecretStr


class PmsRequiredTwoFactorInput(PmsBaseModel):
    code: str


class PmsPasswordPolicy(PmsBaseModel):
    """What a new password has to follow, by rule code."""

    minLength: int
    rules: list[str]
