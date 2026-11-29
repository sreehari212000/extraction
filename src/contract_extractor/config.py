"""Azure OpenAI settings, read from environment variables (optionally from a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import find_dotenv, load_dotenv

DEFAULT_API_VERSION = "2024-10-21"  # first GA version that supports structured outputs on Azure


class AzureConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class AzureSettings:
    api_key: str
    endpoint: str
    deployment: str
    api_version: str = DEFAULT_API_VERSION

    @classmethod
    def missing_vars(cls) -> list[str]:
        # Look for .env from the directory the command is run in (then its parents).
        # Real environment variables take precedence over the file.
        load_dotenv(find_dotenv(usecwd=True))
        required = ("AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT")
        return [v for v in required if not os.environ.get(v, "").strip()]

    @classmethod
    def from_env(cls, deployment: str | None = None) -> "AzureSettings":
        missing = [v for v in cls.missing_vars() if not (v == "AZURE_OPENAI_DEPLOYMENT" and deployment)]
        if missing:
            raise AzureConfigError("Missing environment variables: " + ", ".join(missing))
        return cls(
            api_key=os.environ["AZURE_OPENAI_API_KEY"].strip(),
            endpoint=os.environ["AZURE_OPENAI_ENDPOINT"].strip(),
            deployment=(deployment or os.environ["AZURE_OPENAI_DEPLOYMENT"]).strip(),
            api_version=os.environ.get("AZURE_OPENAI_API_VERSION", "").strip() or DEFAULT_API_VERSION,
        )

    def client(self):
        from openai import AzureOpenAI

        return AzureOpenAI(api_key=self.api_key, azure_endpoint=self.endpoint, api_version=self.api_version)
