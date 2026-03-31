"""
Run this ONCE to delete your old voice model and enroll fresh.
After this, voice auth will use cosine similarity — no more distance issues.

Usage:
    python enroll.py
"""

import os
import pickle
import numpy as np  # fixed: moved to top level

MODEL_FILE = "voice_model.pkl"


def main():
    print("=" * 50)
    print("  JARVIS Voice Enrollment Setup")
    print("=" * 50)

    # Step 1: Delete old model if exists
    if os.path.exists(MODEL_FILE):
        with open(MODEL_FILE, "rb") as f:
            raw = pickle.load(f)

        if isinstance(raw, np.ndarray):
            os.remove(MODEL_FILE)
            print("[SETUP] Old voice model deleted.\n")
        else:
            confirm = input("[SETUP] Existing model found. Delete and re-enroll? (yes/no): ")
            if confirm.lower() == "yes":
                os.remove(MODEL_FILE)
                print("[SETUP] Old model deleted.\n")
            else:
                print("[SETUP] Keeping existing model. Exiting.")
                return
    else:
        print("[SETUP] No existing model found. Starting fresh.\n")

    # Step 2: Enroll
    from speaker_recognition import enroll_owner
    enroll_owner()

    print("\n[SETUP] Enrollment complete!")
    print("[SETUP] You can now run main.py — voice auth will work correctly.")
    print("=" * 50)


if __name__ == "__main__":
    main()