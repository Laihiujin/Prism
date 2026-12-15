"""Persona-only startup hook, inherited by Persona's attach subprocesses."""
import os
if os.environ.get('PRISM_PERSONA_COMPAT') == '1':
    try:
        from persona_browser_compat import install
        install()
    except Exception as exc:
        import sys
        print('PRISM_PERSONA_COMPAT_FAILED: ' + str(exc), file=sys.stderr)
        raise SystemExit(78)  # Never silently launch a different browser identity.
