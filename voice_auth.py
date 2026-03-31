import json
import os

# ─────────────────────────────────────────────
#  IMPORTS from your speaker_recognition module
# ─────────────────────────────────────────────
from speaker_recognition import verify_speaker, enroll_owner, retrain_owner

SECURITY_FILE  = "security.json"
SECRET_PHRASE  = "I am the owner"

# ─────────────────────────────────────────────
#  SESSION STATE
# ─────────────────────────────────────────────
SESSION_OWNER   = None
SESSION_GREETED = False

MAX_VOICE_ATTEMPTS = 5   # deny after 5 consecutive failures in one session


# ─────────────────────────────────────────────
#  SECURITY FILE HELPERS
# ─────────────────────────────────────────────
def load_security() -> dict | None:
    if not os.path.exists(SECURITY_FILE):
        return None
    with open(SECURITY_FILE, "r") as f:
        return json.load(f)


def _save_security(data: dict):
    with open(SECURITY_FILE, "w") as f:
        json.dump(data, f, indent=2)


# ─────────────────────────────────────────────
#  OWNER REGISTRATION
# ─────────────────────────────────────────────
def register_owner(name: str):
    """Save owner name to security.json and trigger voice enrollment."""
    data = load_security() or {}
    data["owner_name"] = name
    _save_security(data)
    print(f"[AUTH] Owner '{name}' registered.")

    # Enroll voice immediately after registration
    enroll_owner()


def delete_owner():
    """Remove owner name from security.json."""
    if not os.path.exists(SECURITY_FILE):
        return
    data = load_security() or {}
    data.pop("owner_name", None)
    _save_security(data)
    print("[AUTH] Owner removed from security file.")


# ─────────────────────────────────────────────
#  SESSION MANAGEMENT
# ─────────────────────────────────────────────
def reset_session():
    """Call this when JARVIS goes to sleep or times out."""
    global SESSION_OWNER, SESSION_GREETED
    SESSION_OWNER   = None
    SESSION_GREETED = False
    print("[AUTH] Session cleared.")


def is_session_active() -> bool:
    return SESSION_OWNER is not None


# ─────────────────────────────────────────────
#  VOICE PHRASE CHECK  (text-based backup)
# ─────────────────────────────────────────────
def verify_voice_phrase(spoken_text: str) -> bool:
    """
    Fallback: checks if Dev spoke the secret phrase.
    Used only when voice model is unavailable.
    """
    return SECRET_PHRASE.lower() in spoken_text.lower()


# ─────────────────────────────────────────────
#  MAIN AUTHENTICATION ENTRY POINT
# ─────────────────────────────────────────────
def authenticate_owner() -> bool:
    """
    Full authentication flow:
      1. Try voice model (cosine similarity)
      2. Allow up to MAX_VOICE_ATTEMPTS
      3. On success → set SESSION_OWNER
      4. On all failures → deny access

    Returns True if Dev is verified, False otherwise.
    """
    global SESSION_OWNER, SESSION_GREETED

    security = load_security()
    owner_name = security.get("owner_name", "Dev") if security else "Dev"

    attempts = 0
    while attempts < MAX_VOICE_ATTEMPTS:
        attempts += 1
        print(f"[AUTH] Voice verification attempt {attempts}/{MAX_VOICE_ATTEMPTS}...")

        verified = verify_speaker()

        if verified:
            SESSION_OWNER   = owner_name
            SESSION_GREETED = False          # reset so JARVIS greets fresh
            print(f"[SYSTEM] Owner verified.")
            return True
        else:
            remaining = MAX_VOICE_ATTEMPTS - attempts
            if remaining > 0:
                print(f"[JARVIS] Voice not recognized. {remaining} attempt(s) left.")
            else:
                print("[JARVIS] Access denied. Too many failed attempts.")

    return False


# ─────────────────────────────────────────────
#  RETRAIN COMMAND  (say "retrain voice")
# ─────────────────────────────────────────────
def handle_retrain_command():
    """
    Called when Dev says 'retrain voice' or 'update voice model'.
    Requires an active session (already verified) for security.
    """
    if not is_session_active():
        print("[AUTH] Must be verified before retraining.")
        return False

    retrain_owner()
    return True