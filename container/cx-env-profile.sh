# Login shells reset PATH in /etc/profile. Non-login Bash may also start
# with a PATH supplied by the assistant. Keep repeated sourcing idempotent.
if [ "${CX_ENV_AVAILABLE:-}" = true ] && [ -n "${CX_ENV_PREFIX:-}" ]; then
    case "${PATH:-}:" in
        "$CX_ENV_PREFIX/bin:"*) ;;
        *) export PATH="$CX_ENV_PREFIX/bin:${PATH:-}" ;;
    esac
fi
