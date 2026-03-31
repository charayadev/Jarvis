import os
import warnings
import numpy as np
import librosa
import sounddevice as sd
import pickle

# ─────────────────────────────────────────────
#  CONFIG
# ─────────────────────────────────────────────
MODEL_FILE           = "voice_model.pkl"
SAMPLE_RATE          = 16000
DURATION             = 3
ENROLL_ROUNDS        = 7
SIMILARITY_THRESHOLD = 0.82
RETRAIN_THRESHOLD    = 0.90


# ─────────────────────────────────────────────
#  AUDIO RECORDING
# ─────────────────────────────────────────────
def record_voice(duration=DURATION) -> np.ndarray:
    print("[MIC] Recording...")
    audio = sd.rec(int(duration * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32")
    sd.wait()
    print("[MIC] Done.")
    return audio.flatten()


# ─────────────────────────────────────────────
#  FEATURE EXTRACTION  (fixed: normalize + suppress warnings)
# ─────────────────────────────────────────────
def extract_features(audio: np.ndarray) -> np.ndarray:
    audio = audio.astype(np.float32)
    max_val = np.max(np.abs(audio))
    if max_val > 0:
        audio = audio / max_val  # normalize — fixes mic volume differences

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # suppress librosa tuning warning
        mfcc        = librosa.feature.mfcc(y=audio, sr=SAMPLE_RATE, n_mfcc=20)
        mfcc_mean   = np.mean(mfcc, axis=1)
        mfcc_std    = np.std(mfcc,  axis=1)
        chroma      = librosa.feature.chroma_stft(y=audio, sr=SAMPLE_RATE)
        chroma_mean = np.mean(chroma, axis=1)
        zcr         = librosa.feature.zero_crossing_rate(audio)
        zcr_mean    = np.mean(zcr)

    return np.concatenate([mfcc_mean, mfcc_std, chroma_mean, [zcr_mean]])


# ─────────────────────────────────────────────
#  COSINE SIMILARITY
# ─────────────────────────────────────────────
def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    norm_a = np.linalg.norm(a)
    norm_b = np.linalg.norm(b)
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return float(np.dot(a, b) / (norm_a * norm_b))


# ─────────────────────────────────────────────
#  ENROLLMENT
# ─────────────────────────────────────────────
def enroll_owner():
    print(f"\n[ENROLL] Starting — {ENROLL_ROUNDS} samples needed.")
    print("[ENROLL] Say 'Jarvis' or any sentence clearly each time.\n")

    samples = []
    for i in range(ENROLL_ROUNDS):
        input(f"  Press Enter then speak sample {i+1}/{ENROLL_ROUNDS}...")
        audio = record_voice()
        if np.max(np.abs(audio)) < 0.01:
            print("  Silent recording — skipping. Try again.")
            continue
        samples.append(extract_features(audio))
        print(f"  Sample {i+1} captured.\n")

    if len(samples) < 3:
        print("[ENROLL] Too few samples. Please try again.")
        return

    model = {
        "samples": samples,
        "mean":    np.mean(samples, axis=0),
        "version": 1,
        "owner":   "Dev"
    }
    with open(MODEL_FILE, "wb") as f:
        pickle.dump(model, f)

    print(f"[ENROLL] Done! {len(samples)} samples saved to {MODEL_FILE}\n")


# ─────────────────────────────────────────────
#  VERIFICATION  (fixed: handles old model format)
# ─────────────────────────────────────────────
def verify_speaker() -> bool:
    if not os.path.exists(MODEL_FILE):
        print("[AUTH] No voice model found. Run enroll_owner() first.")
        return False

    with open(MODEL_FILE, "rb") as f:
        raw = pickle.load(f)

    # FIX: old model was a plain numpy array — detect and reject gracefully
    if isinstance(raw, np.ndarray):
        print("[AUTH] Old model format detected. Delete voice_model.pkl and re-enroll.")
        return False

    model = raw

    if not isinstance(model, dict) or "samples" not in model or len(model["samples"]) == 0:
        print("[AUTH] Model corrupted. Please re-enroll.")
        return False

    audio = record_voice()

    if np.max(np.abs(audio)) < 0.01:
        print("[AUTH] Silent recording — please speak clearly.")
        return False

    features   = extract_features(audio)
    scores     = [cosine_similarity(features, s) for s in model["samples"]]
    best_score = max(scores)
    avg_score  = float(np.mean(scores))

    print(f"[AUTH] Best: {best_score:.4f}  Avg: {avg_score:.4f}  Threshold: {SIMILARITY_THRESHOLD}")

    if best_score >= SIMILARITY_THRESHOLD:
        _maybe_retrain(model, features, best_score)
        return True

    return False


# ─────────────────────────────────────────────
#  AUTO-RETRAIN
# ─────────────────────────────────────────────
def _maybe_retrain(model: dict, new_features: np.ndarray, score: float):
    if score < RETRAIN_THRESHOLD:
        return

    model["samples"].append(new_features)
    if len(model["samples"]) > 20:
        model["samples"] = model["samples"][-20:]

    model["mean"]    = np.mean(model["samples"], axis=0)
    model["version"] = model.get("version", 1) + 1

    with open(MODEL_FILE, "wb") as f:
        pickle.dump(model, f)

    print(f"[AUTH] Model updated (v{model['version']}) — {len(model['samples'])} samples.")


# ─────────────────────────────────────────────
#  FORCE RETRAIN
# ─────────────────────────────────────────────
def retrain_owner():
    if not os.path.exists(MODEL_FILE):
        print("[RETRAIN] No model found. Run enroll_owner() first.")
        return

    with open(MODEL_FILE, "rb") as f:
        model = pickle.load(f)

    print("[RETRAIN] Adding 3 fresh samples.")
    added = 0
    for i in range(3):
        input(f"  Press Enter then speak sample {i+1}/3...")
        audio = record_voice()
        if np.max(np.abs(audio)) < 0.01:
            print("  Silent — skipped.")
            continue
        model["samples"].append(extract_features(audio))
        added += 1

    if len(model["samples"]) > 20:
        model["samples"] = model["samples"][-20:]

    model["mean"]    = np.mean(model["samples"], axis=0)
    model["version"] = model.get("version", 1) + 1

    with open(MODEL_FILE, "wb") as f:
        pickle.dump(model, f)

    print(f"[RETRAIN] {added} samples added. Total: {len(model['samples'])} (v{model['version']})")