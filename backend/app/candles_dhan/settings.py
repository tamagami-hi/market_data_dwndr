"""The candle job's settings, read apart from the backend's.

The backend's ``Settings`` refuses to start on a bad value. It must not know the ``DHAN_``
names, or a typing error in a Dhan seed would stop live capture; this class checks them.
"""

from __future__ import annotations

from datetime import date
from functools import cached_property
from pathlib import Path
from typing import Annotated

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.candles_dhan.sessions import Sessions
from app.ops.candle_requests import FILENAME, RequestCap
from app.ops.market_overrides import MarketOverrideStore
from app.token_service.client import (
    TOKEN_BROKER_HOST_SUFFIX,
    TOKEN_PATH,
    TokenRequest,
    is_token_api_url,
)
from app.token_service.totp import TotpSeedError, decode_seed

BROKER = "dhan"
DEFAULT_PATH = Path("/srv/data/DATA_DOWNLOADER/OHLC")
MAX_CLIENT_ID = 20


class CandleSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    kite_token_broker_url: AnyHttpUrl | None = Field(
        default=None, description="The token API both brokers' accounts use"
    )
    dhan_client_id: str | None = Field(default=None, description="The Dhan account's client id")
    dhan_token_broker_totp_seed: SecretStr | None = Field(
        default=None, description="The account's token API seed (base32)"
    )
    dhan_token_broker_cf_client_id: SecretStr | None = Field(
        default=None, description="Cloudflare Access service token Client ID"
    )
    dhan_token_broker_cf_client_secret: SecretStr | None = Field(
        default=None, description="Cloudflare Access service token Client Secret"
    )
    dhan_candles_path: Path = Field(
        default=DEFAULT_PATH, description="The OHLC folder StrategySpace reads"
    )
    dhan_candles_from: date | None = Field(
        default=None,
        description=(
            "The first day this job writes, the day after FYERS' last. Unset: it keeps "
            "Dhan's raw answers and writes no day file."
        ),
    )
    market_holidays: Annotated[tuple[date, ...], NoDecode] = Field(default=())
    market_special_sessions: Annotated[tuple[date, ...], NoDecode] = Field(
        default=(), description="Weekends and holidays on which the exchange trades all the same"
    )
    dhan_progress_file: Path | None = Field(
        default=None, description="Where the dashboard's page reads what the job is doing"
    )
    market_calendar_file: Path | None = Field(
        default=None,
        description="The backend's copy of the days entered on the dashboard; read, never written",
    )

    @field_validator("*", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object, info) -> object:
        """Compose passes a value the operator has not set as an empty string."""
        if isinstance(value, str) and not value.strip():
            return cls.model_fields[info.field_name].default
        return value.strip() if isinstance(value, str) else value

    @field_validator("market_holidays", "market_special_sessions", mode="before")
    @classmethod
    def _split_dates(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return tuple(part.strip() for part in value.split(",") if part.strip())

    @model_validator(mode="after")
    def _validate_account(self) -> CandleSettings:
        values = {
            "DHAN_CLIENT_ID": self.dhan_client_id,
            "DHAN_TOKEN_BROKER_TOTP_SEED": self.dhan_token_broker_totp_seed,
            "DHAN_TOKEN_BROKER_CF_CLIENT_ID": self.dhan_token_broker_cf_client_id,
            "DHAN_TOKEN_BROKER_CF_CLIENT_SECRET": self.dhan_token_broker_cf_client_secret,
        }
        if all(value is None for value in values.values()):
            return self
        missing = [name for name, value in values.items() if value is None]
        if missing:
            raise ValueError(
                f"{', '.join(values)} must be set together; missing {', '.join(missing)}"
            )
        if not self.dhan_client_id.isalnum() or len(self.dhan_client_id) > MAX_CLIENT_ID:
            raise ValueError(f"DHAN_CLIENT_ID must be up to {MAX_CLIENT_ID} letters or digits")
        try:
            decode_seed(self.dhan_token_broker_totp_seed.get_secret_value())
        except TotpSeedError as exc:
            raise ValueError(f"DHAN_TOKEN_BROKER_TOTP_SEED: {exc}") from exc
        if self.kite_token_broker_url is None or not is_token_api_url(self.kite_token_broker_url):
            raise ValueError(
                "KITE_TOKEN_BROKER_URL must be the broker login service's HTTPS token API, "
                f"https://<subdomain>{TOKEN_BROKER_HOST_SUFFIX}{TOKEN_PATH}"
            )
        return self

    @cached_property
    def sessions(self) -> Sessions:
        """One for the whole job, so that what is entered on the dashboard is read once."""
        return self.new_sessions()

    def new_sessions(self) -> Sessions:
        entered = self.market_calendar_file
        return Sessions(
            frozenset(self.market_holidays),
            frozenset(self.market_special_sessions),
            MarketOverrideStore(entered) if entered is not None else None,
        )

    @cached_property
    def request_cap(self) -> RequestCap:
        """The requests a day from the dashboard, which lie beside its copy of the calendar."""
        entered = self.market_calendar_file
        return RequestCap(entered.with_name(FILENAME) if entered is not None else None)

    def token_request(self) -> TokenRequest | None:
        """What to send the token API, or ``None`` when no Dhan account is set."""
        if self.dhan_client_id is None:
            return None
        return TokenRequest(
            url=str(self.kite_token_broker_url),
            broker=BROKER,
            client_id=self.dhan_client_id.upper(),
            seed=decode_seed(self.dhan_token_broker_totp_seed.get_secret_value()),
            cf_client_id=self.dhan_token_broker_cf_client_id.get_secret_value(),
            cf_client_secret=self.dhan_token_broker_cf_client_secret.get_secret_value(),
        )
