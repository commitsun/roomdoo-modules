import math
from typing import Annotated, Any

from extendable_pydantic import ExtendableBaseModel
from pydantic import BeforeValidator, ConfigDict, ValidationInfo, model_validator

# Context key under which a model is validated from a request: see
# LegacyBaseModel._leave_out_unknown_fields.
INPUT_CONTEXT = "pms_fastapi_legacy_input"


def _integer(value):
    """Cast as the Integer fields of marshmallow did, with int().

    So "5" and 5.7 give 5, while booleans and "5.7" are refused.
    """
    if value is None:
        raise ValueError("Field may not be null.")
    if isinstance(value, bool):
        raise ValueError("Not a valid integer.")
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError) as e:
        raise ValueError("Not a valid integer.") from e


def _float(value):
    """Cast as the Float fields of marshmallow did, with float().

    Booleans, nan and infinity are refused.
    """
    if value is None:
        raise ValueError("Field may not be null.")
    if isinstance(value, bool):
        raise ValueError("Not a valid number.")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as e:
        raise ValueError("Not a valid number.") from e
    if math.isnan(number) or math.isinf(number):
        raise ValueError("Special numeric values (nan or infinity) are not permitted.")
    return number


def _optional_id_query(value):
    """Integer id that also accepts the empty values of a query string.

    Query parameters arrive as text, so a reservation without pricelist is
    sent as ``pricelistId=null``, which a plain integer rejects with "Not a
    valid integer". Other texts (e.g. ``undefined``) are still rejected: they
    mean a client bug, not "no pricelist".
    """
    if value in ("", "null") or value is None:
        return None
    return _integer(value)


LegacyInt = Annotated[int, BeforeValidator(_integer)]
LegacyFloat = Annotated[float, BeforeValidator(_float)]
OptionalIdQueryInt = Annotated[int | None, BeforeValidator(_optional_id_query)]


class LegacyBaseModel(ExtendableBaseModel):
    """What the datamodels of pms_api_rest were.

    Building one checks its values, and a field the model does not declare is
    refused, as marshmallow did. Only the input of a request leaves out the
    fields it does not know.
    """

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _read_another_schema(cls, data: Any) -> Any:
        """A nested field of a datamodel took any datamodel as it was and
        answered, of its own fields, those the datamodel had: another schema
        handed over in its place is read the same way."""
        if isinstance(data, LegacyBaseModel) and not isinstance(data, cls):
            return {
                name: value
                for name, value in data
                if name in data.model_fields_set and name in cls.model_fields
            }
        return data

    @model_validator(mode="before")
    @classmethod
    def _leave_out_unknown_fields(cls, data: Any, info: ValidationInfo) -> Any:
        if info.context and info.context.get(INPUT_CONTEXT) and isinstance(data, dict):
            return {
                key: value for key, value in data.items() if key in cls.model_fields
            }
        return data
