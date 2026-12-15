"""Read only the Dashboard's nominated custom model key on each resolution."""

import hmac
import runpy
import sys
from functools import wraps
from pathlib import Path

KEY = "HERMES_CUSTOM_PIANYITOKEN_API_KEY"
ENDPOINT = "https://www.pianyitoken.top"
MODEL = "deepseek-v4.1-flash"
DASHBOARD_ENV = Path("/app/runtime-data/hermes-home/.env")


def shared_key():
    from dotenv import dotenv_values

    value = dotenv_values(DASHBOARD_ENV, interpolate=False).get(KEY)
    if not isinstance(value, str) or not value.strip() or any(x.isspace() for x in value):
        raise RuntimeError("Set the shared main-model key in Hermes Dashboard → Keys.")
    return value


def wrap_resolver(resolve, get_config, read_key=shared_key):
    @wraps(resolve)
    def wrapped(*args, **kwargs):
        runtime = resolve(*args, **kwargs)
        model = get_config().get("model") or {}
        if not isinstance(model, dict) or not isinstance(runtime, dict):
            return runtime
        if (model.get("provider") != "custom" or model.get("default") != MODEL
                or model.get("key_env") != KEY or str(model.get("base_url", "")).rstrip("/") != ENDPOINT):
            return runtime
        if (kwargs.get("requested") not in (None, "custom") or kwargs.get("explicit_api_key")
                or kwargs.get("target_model") not in (None, MODEL)):
            return runtime
        explicit_url = kwargs.get("explicit_base_url")
        if explicit_url and explicit_url.rstrip("/") != ENDPOINT:
            return runtime
        if runtime.get("provider") != "custom" or str(runtime.get("base_url", "")).rstrip("/") != ENDPOINT:
            raise RuntimeError("Shared Hermes model did not resolve to its configured endpoint.")
        result = {**runtime, "api_key": read_key(), "source": "prism-dashboard-shared"}
        # Do not let a Bot-local credential pool replace the Dashboard's effective key.
        result.pop("credential_pool", None)
        return result

    return wrapped


def main():
    from hermes_cli import runtime_provider
    from hermes_cli.config import load_config

    runtime_provider.resolve_runtime_provider = wrap_resolver(
        runtime_provider.resolve_runtime_provider, load_config
    )
    if sys.argv[1:] == ["--verify-shared-model"]:
        result = runtime_provider.resolve_runtime_provider(requested="custom", target_model=MODEL)
        if (result.get("source") != "prism-dashboard-shared" or
                not hmac.compare_digest(result.get("api_key", ""), shared_key())):
            raise SystemExit("Shared credential did not resolve")
        print("Shared Dashboard credential resolved; no provider request made")
        return
    runpy.run_module("hermes_cli.main", run_name="__main__")


if __name__ == "__main__":
    main()
