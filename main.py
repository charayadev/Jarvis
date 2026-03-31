from voice_input import listen_voice
from voice_output import speak
import reminders_manager as rm
import pywhatkit
import wikipedia
import webbrowser
from datetime import datetime
import config
import os
import time
import shutil
import pyautogui
import subprocess
import psutil
import json
import email_manager as em
import smtplib
from ai_engine import ask_ai
import tray_manager
import threading
import voice_auth
import pin_auth
import security_state
from secure_storage import encrypt, decrypt
from secure_actions import execute_secure_action, log_security
from vision.screen_reader import read_screen
from language.language_manager import detect_language
from code_runner.runner import run_python, run_cpp
from secure_storage import key_health_check
from deep_translator import GoogleTranslator
from ai_engine import warmup_ai

# ── NEW: use the upgraded auth module (cosine similarity) ──
from voice_auth import authenticate_owner, reset_session, is_session_active

warmup_ai()


# ─────────────────────────────────────────────
#  CONSTANTS
# ─────────────────────────────────────────────
GREET_WORDS = {
    "good morning", "good evening", "good afternoon",
    "hello", "hi", "hey"
}

SYSTEM_TRIGGER_WORDS = {
    "open", "delete", "shutdown", "restart", "run",
    "kill", "create", "send", "read", "lock",
    "start", "stop", "screenshot", "folder", "minimize",
    "minimise", "battery", "cpu", "ram", "memory"
}

# Commands that are clearly knowledge questions — always go to AI
KNOWLEDGE_TRIGGERS = {
    "what is", "what are", "who is", "who are",
    "explain", "define", "tell me about", "how does",
    "how do", "why is", "why does", "kya hai",
    "kya hota", "batao", "samjhao", "describe"
}

WORKFLOWS = {
    "study": ["open notepad", "open browser"],
    "work":  ["open browser"],
    "focus": ["minimise all"]
}

BASE_DIR = os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop")
if not os.path.exists(BASE_DIR):
    speak("Base directory not found")
    exit()

USAGE_LOG_FILE     = "usage_log.json"
EXECUTION_LOG_FILE = "execution_log.json"


# ─────────────────────────────────────────────
#  SESSION STATE
# ─────────────────────────────────────────────
OWNER_VERIFIED        = False
LAST_WAKE_TIME        = 0
LAST_AI_CALL_TIME     = 0
AI_MIN_GAP            = 3        # seconds between AI calls

WAITING_FOR_COMMAND   = False
WAITING_FOR_PIN       = False
PENDING_SECURE_ACTION = None
EMAIL_PIN_VERIFIED    = False

AI_CONTEXT            = []
MAX_CONTEXT           = 10       # was 5 — increased for real conversation

PENDING_HABIT_ACTION  = None
PENDING_EMAIL         = None
LAST_USER_INTERACTION = time.time()
IDLE_THRESHOLD_SECONDS = 45      # slightly more forgiving than before

LAST_HABIT_SUGGESTION_TIME = {}


# ─────────────────────────────────────────────
#  AI CALL LOGIC  (FIXED — was blocking knowledge Qs)
# ─────────────────────────────────────────────
def should_call_ai(text: str, command_handled: bool) -> bool:
    """
    Returns True ONLY when no system command matched AND
    the input looks like a genuine knowledge/question request.

    FIX: knowledge triggers (what is, explain, etc.) now always
    reach AI — they were incorrectly blocked before.
    """
    if command_handled:
        return False

    if len(text.split()) < 2:
        return False

    # ── Knowledge questions ALWAYS go to AI (was missing before) ──
    for trigger in KNOWLEDGE_TRIGGERS:
        if text.startswith(trigger) or trigger in text:
            return True

    # ── Greetings never go to AI ──
    for word in GREET_WORDS:
        if word in text:
            return False

    # ── System commands never go to AI ──
    for word in SYSTEM_TRIGGER_WORDS:
        if word in text:
            return False

    # ── Anything else with 3+ words → AI ──
    return len(text.split()) >= 3


# ─────────────────────────────────────────────
#  MULTI-APPROACH AI REPLY  (Tony Stark style)
# ─────────────────────────────────────────────
def ask_ai_multi(text: str, lang: str) -> str:
    """
    Sends prompt to AI engine with a system instruction that forces
    JARVIS to reply like a real assistant — concise primary answer
    + one alternative angle when helpful.
    Optimized: single API call, not multiple.
    """
    system_hint = (
        "You are JARVIS, Dev's personal AI assistant. "
        "Reply in 2–3 sentences max. Be direct and confident. "
        "If there are two useful angles to the answer, mention both briefly. "
        "Never say 'I am an AI' or 'I cannot'. "
        "Speak like a knowledgeable assistant, not a search engine."
    )

    if lang == "hi":
        try:
            text = GoogleTranslator(source="hi", target="en").translate(text)
        except Exception:
            speak("Translation failed. Answering in English.")

    prompt = f"{system_hint}\n\n{build_prompt(text)}"
    return ask_ai(prompt, idle=is_idle())


# ─────────────────────────────────────────────
#  CONTEXT MANAGEMENT
# ─────────────────────────────────────────────
def add_to_context(role: str, text: str):
    AI_CONTEXT.append(f"{role}: {text}")
    if len(AI_CONTEXT) > MAX_CONTEXT:
        AI_CONTEXT.pop(0)


def build_prompt(user_text: str) -> str:
    context_text = "\n".join(AI_CONTEXT)
    return f"{context_text}\nUser: {user_text}" if context_text else user_text


def clear_ai_context():
    AI_CONTEXT.clear()


# ─────────────────────────────────────────────
#  SLEEP / IDLE
# ─────────────────────────────────────────────
def is_idle() -> bool:
    return time.time() - LAST_USER_INTERACTION > IDLE_THRESHOLD_SECONDS


def go_to_sleep():
    """
    FIX: OWNER_VERIFIED is NO LONGER reset here.
    Sleep now only stops listening for the next command.
    Owner stays verified for the whole session until 'stop'/'goodbye'.
    """
    global WAITING_FOR_COMMAND, EMAIL_PIN_VERIFIED
    WAITING_FOR_COMMAND = False
    EMAIL_PIN_VERIFIED  = False
    print("[SYSTEM]: Jarvis sleeping.")


def full_logout():
    """Called only on 'stop' / 'exit' / 'goodbye'."""
    global OWNER_VERIFIED, WAITING_FOR_COMMAND, EMAIL_PIN_VERIFIED
    OWNER_VERIFIED      = False
    WAITING_FOR_COMMAND = False
    EMAIL_PIN_VERIFIED  = False
    reset_session()
    print("[SYSTEM]: JARVIS logged out.")


# ─────────────────────────────────────────────
#  SYSTEM COMMANDS
# ─────────────────────────────────────────────
def lock_pc():
    speak("Locking the system")
    os.system("rundll32.exe user32.dll,LockWorkStation")


def list_processes():
    for proc in psutil.process_iter(['pid', 'name']):
        print(proc.info)
    speak("Running processes listed on screen")


def take_screenshot():
    pyautogui.screenshot("screenshot.png")
    speak("Screenshot saved")


def minimise_all():
    pyautogui.hotkey("win", "d")
    speak("All windows minimised")


def say_time(lang):
    time_now = datetime.now().strftime("%I:%M %p")
    if lang == "hi":
        speak(f"Abhi samay hai {time_now}")
    else:
        speak(f"The current time is {time_now}")


def greet_lang(lang):
    hour = datetime.now().hour
    if lang == "hi":
        if hour < 12:
            speak("Suprabhat, main aapki madad kar sakta hoon")
        elif hour < 17:
            speak("Shubh dopahar")
        else:
            speak("Shubh sandhya")
    else:
        greet()


def greet():
    hour = datetime.now().hour
    if hour < 12:
        speak("Good morning, how can I help you")
    elif hour < 17:
        speak("Good afternoon, how can I help you")
    else:
        speak("Good evening, how can I help you")


def tell_time():
    current_time = datetime.now().strftime("%I:%M %p")
    speak(f"The current time is {current_time}")


def tell_date():
    today = datetime.now().strftime("%B %d, %Y")
    speak(f"Today's date is {today}")


def tell_day():
    day = datetime.now().strftime("%A")
    speak(f"Today is {day}")


def open_notepad():
    speak("Opening Notepad")
    subprocess.Popen("notepad")


def open_calculator():
    speak("Opening Calculator")
    os.system("calc")


def cpu_usage():
    usage = psutil.cpu_percent(interval=1)
    speak(f"CPU usage is {usage} percent")


def ram_usage():
    ram = psutil.virtual_memory().percent
    speak(f"RAM usage is {ram} percent")


def battery_status():
    battery = psutil.sensors_battery()
    if battery:
        speak(f"Battery level is {battery.percent} percent")
    else:
        speak("Battery information not available")


def google_search(query):
    speak(f"Searching Google for {query}")
    pywhatkit.search(query)


def youtube_search(query):
    speak(f"Searching YouTube for {query}")
    pywhatkit.playonyt(query)


def wikipedia_search(query):
    try:
        result = wikipedia.summary(query, sentences=2)
        speak(result)
    except Exception:
        speak("No Wikipedia result found")


def play_song(song):
    speak(f"Playing {song} on YouTube")
    pywhatkit.playonyt(song)


def create_folder(name):
    path = os.path.join(BASE_DIR, name)
    if not os.path.exists(path):
        os.mkdir(path)
        speak(f"Folder {name} created")
    else:
        speak("Folder already exists")


def list_files():
    files = os.listdir(BASE_DIR)
    if files:
        for f in files:
            print(f)
        speak("Files listed on screen")
    else:
        speak("Folder is empty")


def open_folder(name):
    path = os.path.join(BASE_DIR, name)
    if os.path.exists(path):
        os.startfile(path)
        speak(f"Opening folder {name}")
    else:
        speak("Folder not found")


def find_file(name):
    for root, dirs, files in os.walk(BASE_DIR):
        if name in files:
            speak(f"File found at {root}")
            return
    speak("File not found")


def morning_routine():
    speak("Good morning Dev")
    tell_time()
    speak("Opening your morning news")
    webbrowser.open("https://news.google.com")
    speak("Stay focused and make today productive")


def evening_routine():
    speak("Good evening Dev")
    tell_time()
    speak("You may want to wrap up your work")
    speak("Remember to rest well and recharge")


def execute_action(action):
    if action == "open notepad":
        open_notepad()
    elif action == "open browser":
        webbrowser.open("https://www.google.com")
    elif action == "minimise all":
        minimise_all()


def run_workflow(name):
    actions = WORKFLOWS.get(name)
    if not actions:
        speak("No such workflow found")
        return
    speak(f"Starting {name} workflow")
    for action in actions:
        execute_action(action)


# ─────────────────────────────────────────────
#  USAGE / HABIT LOGGING
# ─────────────────────────────────────────────
def load_usage_log():
    if not os.path.exists(USAGE_LOG_FILE):
        return []
    try:
        with open(USAGE_LOG_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return []


def save_usage_log(logs):
    with open(USAGE_LOG_FILE, "w") as f:
        json.dump(logs, f, indent=2)


def log_command(command):
    logs = load_usage_log()
    logs.append({"command": encrypt(command), "hour": datetime.now().hour})
    save_usage_log(logs)


def log_execution(file, result, error=None):
    entry = {
        "file":   file,
        "time":   datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "result": result,
        "error":  error
    }
    try:
        logs = []
        if os.path.exists(EXECUTION_LOG_FILE):
            with open(EXECUTION_LOG_FILE, "r") as f:
                logs = json.load(f)
        logs.append(entry)
        with open(EXECUTION_LOG_FILE, "w") as f:
            json.dump(logs, f, indent=2)
    except Exception:
        pass


def analyze_habits():
    logs  = load_usage_log()
    stats = {}
    for log in logs:
        command = decrypt(log["command"])
        key     = (command, log["hour"])
        stats[key] = stats.get(key, 0) + 1
    return stats


def reset_habits():
    try:
        if os.path.exists(USAGE_LOG_FILE):
            os.remove(USAGE_LOG_FILE)
        speak("Habit memory reset successfully")
    except Exception:
        speak("I could not reset habits")


def get_time_context():
    hour = datetime.now().hour
    if 5  <= hour <= 11: return "morning"
    if 12 <= hour <= 16: return "afternoon"
    if 17 <= hour <= 21: return "evening"
    return "night"


def habit_suggestions():
    global PENDING_HABIT_ACTION
    habits      = analyze_habits()
    current_hour = datetime.now().hour
    now         = time.time()

    for (command, hour), count in habits.items():
        if hour != current_hour:
            continue
        last_time = LAST_HABIT_SUGGESTION_TIME.get(command, 0)
        if now - last_time < 10:
            continue
        context = get_time_context()
        if count >= 5:
            PENDING_HABIT_ACTION = command
            speak(f"You often {command} in the {context}. Should I do it now?")
            LAST_HABIT_SUGGESTION_TIME[command] = now
            break
        elif count >= 3:
            speak(f"You usually {command} in the {context}")
            LAST_HABIT_SUGGESTION_TIME[command] = now
            break


# ─────────────────────────────────────────────
#  MAIN LOOP
# ─────────────────────────────────────────────
def main():
    global PENDING_HABIT_ACTION, PENDING_EMAIL
    global WAITING_FOR_COMMAND, WAITING_FOR_PIN
    global PENDING_SECURE_ACTION
    global OWNER_VERIFIED, LAST_WAKE_TIME, LAST_AI_CALL_TIME
    global LAST_USER_INTERACTION

    speak(config.WAKE_MESSAGE)

    if not key_health_check():
        speak("Encryption key missing. Security risk.")
    if not config.EMAIL_USER or not config.EMAIL_PASS:
        speak("Email configuration missing.")

    active = False

    while True:
        # ── Tray gate ──
        if not tray_manager.JARVIS_ACTIVE:
            time.sleep(1)
            continue

        rm.check_reminders(speak)

        if not security_state.LISTENING_ENABLED:
            time.sleep(0.5)
            continue

        text = listen_voice()

        if not text:
            rm.alarm_idle_ping(speak)
            time.sleep(0.5)
            continue

        text = text.lower().strip()
        LAST_USER_INTERACTION = time.time()

        # ── Mic privacy controls ──
        if "disable listening" in text:
            security_state.LISTENING_ENABLED = False
            speak("Listening disabled")
            continue
        if "enable listening" in text:
            security_state.LISTENING_ENABLED = True
            speak("Listening enabled")
            continue

        # ── Hard stop ──
        if any(w in text for w in ("exit", "stop", "goodbye")):
            speak(config.EXIT_MESSAGE)
            tray_manager.JARVIS_ACTIVE = False
            active = False
            full_logout()
            print("[SYSTEM]: JARVIS stopped. GUI still running.")
            continue

        lang = detect_language(text)
        command_handled = False

        # ─────────────────────────────────────
        #  PIN INPUT HANDLER
        # ─────────────────────────────────────
        if WAITING_FOR_PIN:
            pin = "".join(filter(str.isdigit, text))

            if pin_auth.verify_pin(pin):
                speak("Access granted.")
                action = PENDING_SECURE_ACTION[0]
                value  = PENDING_SECURE_ACTION[1]

                if action == "email":
                    EMAIL_PIN_VERIFIED = True
                    to_name = "me"
                    subject = "Test Email from Jarvis"
                    body    = "Hello Dev, this is a test email sent by Jarvis."
                    msg = em.send_email(to_name, subject, body, speak)
                    if msg:
                        PENDING_EMAIL = msg
                        speak("Email prepared. Say yes to send it.")
                    else:
                        speak("I could not prepare the email.")

                elif action == "run_python":
                    log_security(f"RUN_PYTHON {value}")
                    try:
                        output = run_python(value)
                        speak(output[:300])
                        log_execution(value, "SUCCESS")
                    except Exception as e:
                        speak("Execution failed")
                        log_execution(value, "FAIL", str(e))

                elif action == "run_cpp":
                    log_security(f"RUN_CPP {value}")
                    try:
                        output = run_cpp(value)
                        speak(output[:300])
                        log_execution(value, "SUCCESS")
                    except Exception as e:
                        speak("Execution failed")
                        log_execution(value, "FAIL", str(e))

                elif action == "change_pin":
                    speak("Say your new PIN")
                    new_pin = listen_voice()
                    if new_pin and new_pin.isdigit():
                        pin_auth.change_pin(new_pin)
                        speak("PIN changed successfully")
                    else:
                        speak("Invalid PIN format")

                elif action == "screen_read":
                    try:
                        content = read_screen()
                        if content:
                            speak(content.replace("\n", " ")[:200])
                        else:
                            speak("Nothing readable on screen")
                    except Exception:
                        speak("Screen reading failed")

                elif action == "register_voice":
                    speak("Say your name to register as owner")
                    name = listen_voice()
                    if name:
                        voice_auth.register_owner(name)
                        speak("Voice profile registered successfully")
                    else:
                        speak("Registration failed")

                elif action == "retrain_voice":
                    voice_auth.handle_retrain_command()
                    speak("Voice model updated")

                else:
                    execute_secure_action(action, value)

            else:
                speak("Access denied.")
                time.sleep(2)
                if pin_auth.is_locked():
                    speak("PIN locked for 60 seconds.")
                EMAIL_PIN_VERIFIED = False

            WAITING_FOR_PIN       = False
            PENDING_SECURE_ACTION = None
            active                = False
            continue

        # ─────────────────────────────────────
        #  WAKE WORD + VOICE AUTH
        #  FIX: authenticate_owner() uses cosine
        #  similarity — no more distance numbers
        # ─────────────────────────────────────
        if not active:
            if "yes" in text and OWNER_VERIFIED and (PENDING_HABIT_ACTION or PENDING_EMAIL):
                active = True

            elif config.WAKE_WORD in text:
                # Debounce
                if time.time() - LAST_WAKE_TIME < 2:
                    continue
                LAST_WAKE_TIME = time.time()

                # ── Use new cosine-similarity auth ──
                if not authenticate_owner():
                    speak("Voice not recognized. Access denied.")
                    active = False
                    continue

                OWNER_VERIFIED      = True
                active              = True
                WAITING_FOR_COMMAND = True
                speak("Welcome back")

                # Wake word alone → wait for next command
                if text.strip() == config.WAKE_WORD:
                    continue
            else:
                continue

        # ── Habit idle suggestion ──
        if (
            OWNER_VERIFIED and not active and
            not WAITING_FOR_COMMAND and
            not PENDING_HABIT_ACTION and
            not PENDING_EMAIL and
            is_idle()
        ):
            habit_suggestions()

        # ── Owner check ──
        if active and not OWNER_VERIFIED:
            speak("Please authenticate first.")
            active = False
            continue

        # ── Ignore noise ──
        if len(text) < 3:
            continue

        # ─────────────────────────────────────
        #  COMMAND MATCHING
        # ─────────────────────────────────────

        # Greetings
        if any(greet in text for greet in GREET_WORDS):
            greet_lang(lang)
            command_handled = True
            active = False
            go_to_sleep()

        elif "time" in text or "samay" in text:
            say_time(lang)
            command_handled = True
            active = False
            go_to_sleep()

        elif "date" in text:
            tell_date()
            command_handled = True
            active = False
            go_to_sleep()

        elif "day" in text:
            tell_day()
            command_handled = True
            active = False
            go_to_sleep()

        elif "open notepad" in text:
            open_notepad()
            log_command("open notepad")
            command_handled = True
            active = False
            go_to_sleep()

        elif "open calculator" in text or "open calc" in text:
            open_calculator()
            command_handled = True
            active = False
            go_to_sleep()

        elif "cpu" in text:
            cpu_usage()
            command_handled = True
            active = False
            go_to_sleep()

        elif "ram" in text or "memory" in text:
            ram_usage()
            command_handled = True
            active = False
            go_to_sleep()

        elif "battery" in text:
            battery_status()
            command_handled = True
            active = False
            go_to_sleep()

        elif "search google for" in text:
            google_search(text.replace("search google for", "").strip())
            command_handled = True
            active = False
            go_to_sleep()

        elif "youtube search" in text:
            youtube_search(text.replace("youtube search", "").strip())
            command_handled = True
            active = False
            go_to_sleep()

        elif "wikipedia" in text:
            wikipedia_search(text.replace("wikipedia", "").strip())
            command_handled = True
            active = False
            go_to_sleep()

        elif "play song" in text:
            play_song(text.replace("play song", "").strip())
            command_handled = True
            active = False
            go_to_sleep()

        elif "create folder" in text:
            create_folder(text.replace("create folder", "").strip())
            command_handled = True
            active = False
            go_to_sleep()

        elif "list files" in text:
            list_files()
            command_handled = True
            active = False
            go_to_sleep()

        elif "open folder" in text:
            open_folder(text.replace("open folder", "").strip())
            command_handled = True
            active = False
            go_to_sleep()

        elif "delete file" in text:
            if pin_auth.is_locked():
                speak("Access temporarily locked. Try later.")
                active = False
                continue
            speak("This action is protected. Please say your PIN.")
            WAITING_FOR_PIN       = True
            PENDING_SECURE_ACTION = ("delete", text.replace("delete file", "").strip())
            command_handled = True
            active = False

        elif "find file" in text:
            find_file(text.replace("find file", "").strip())
            command_handled = True
            active = False
            go_to_sleep()

        elif "lock pc" in text:
            lock_pc()
            command_handled = True
            active = False
            go_to_sleep()

        elif "restart pc" in text:
            speak("This action is protected. Please say your PIN.")
            WAITING_FOR_PIN       = True
            PENDING_SECURE_ACTION = ("restart", None)
            command_handled = True
            active = False

        elif "shutdown pc" in text:
            speak("This action is protected. Please say your PIN.")
            WAITING_FOR_PIN       = True
            PENDING_SECURE_ACTION = ("shutdown", None)
            command_handled = True
            active = False

        elif "list processes" in text:
            list_processes()
            command_handled = True
            active = False
            go_to_sleep()

        elif "kill process" in text:
            speak("This action is protected. Please say your PIN.")
            WAITING_FOR_PIN       = True
            PENDING_SECURE_ACTION = ("kill", text.replace("kill process", "").strip())
            command_handled = True
            active = False

        elif "take screenshot" in text:
            take_screenshot()
            command_handled = True
            active = False
            go_to_sleep()

        elif "minimise all" in text or "minimize all" in text:
            minimise_all()
            command_handled = True
            active = False
            go_to_sleep()

        elif "change my pin" in text:
            speak("Please say your current PIN")
            WAITING_FOR_PIN       = True
            PENDING_SECURE_ACTION = ("change_pin", None)
            command_handled = True
            active = False

        elif "retrain voice" in text or "update voice model" in text:
            speak("This action is protected. Please say your PIN.")
            WAITING_FOR_PIN       = True
            PENDING_SECURE_ACTION = ("retrain_voice", None)
            command_handled = True
            active = False

        elif any(k in text for k in (
            "remind me to", "set alarm for", "set the alarm for",
            "daily alarm", "set daily alarm for", "every day alarm"
        )):
            reminder = rm.parse_reminder(text)
            if reminder:
                if rm.add_reminder(reminder):
                    speak("Daily reminder set" if reminder.get("repeat") == "daily" else "Reminder saved")
                else:
                    speak("This reminder already exists")
            else:
                speak("I could not understand the reminder")
            command_handled = True
            active = False
            go_to_sleep()

        elif "snooze" in text:
            words   = text.split()
            minutes = next((int(w) for w in words if w.isdigit()), 5)
            speak(f"Snoozed for {minutes} minutes" if rm.snooze_last(minutes) else "Nothing to snooze")
            command_handled = True
            active = False
            go_to_sleep()

        elif "stop alarm" in text or "dismiss alarm" in text:
            speak("Alarm stopped" if rm.stop_alarm() else "No active alarm")
            command_handled = True
            active = False
            go_to_sleep()

        elif "list reminders" in text:
            reminders = rm.load_reminders()
            if not reminders:
                speak("No reminders set")
            for r in reminders:
                speak(f"{r['task']} at {r['time']}")
            command_handled = True
            active = False
            go_to_sleep()

        elif "reset my habits" in text or "clear my habits" in text:
            reset_habits()
            command_handled = True
            active = False
            go_to_sleep()

        elif "run python file" in text:
            if pin_auth.is_locked():
                speak("Access temporarily locked.")
                active = False
                continue
            speak("This action is protected. Please say your PIN.")
            WAITING_FOR_PIN       = True
            PENDING_SECURE_ACTION = ("run_python", text.replace("run python file", "").strip())
            command_handled = True
            active = False

        elif "compile c plus plus" in text or "run c plus plus" in text:
            if pin_auth.is_locked():
                speak("Access temporarily locked.")
                active = False
                continue
            speak("This action is protected. Please say your PIN.")
            filename = text.replace("compile c plus plus", "").replace("run c plus plus", "").strip()
            WAITING_FOR_PIN       = True
            PENDING_SECURE_ACTION = ("run_cpp", filename)
            command_handled = True
            active = False

        elif "morning routine" in text:
            morning_routine()
            log_command("morning routine")
            command_handled = True
            active = False
            go_to_sleep()

        elif "evening routine" in text:
            evening_routine()
            command_handled = True
            active = False
            go_to_sleep()

        elif "start" in text and not any(w in text for w in KNOWLEDGE_TRIGGERS):
            run_workflow(text.replace("start", "").strip())
            command_handled = True
            active = False
            go_to_sleep()

        elif "read the screen" in text or "read screen" in text:
            speak("This action is protected. Please say your PIN.")
            WAITING_FOR_PIN       = True
            PENDING_SECURE_ACTION = ("screen_read", None)
            command_handled = True
            active = False

        elif "send email" in text:
            speak("This action is protected. Please say your PIN.")
            WAITING_FOR_PIN       = True
            PENDING_SECURE_ACTION = ("email", None)
            command_handled = True
            active = False

        elif "register my voice" in text:
            speak("This action is protected. Please say your PIN.")
            WAITING_FOR_PIN       = True
            PENDING_SECURE_ACTION = ("register_voice", None)
            command_handled = True
            active = False

        elif "delete my voice profile" in text:
            voice_auth.delete_owner()
            speak("Voice profile deleted")
            command_handled = True
            active = False
            go_to_sleep()

        elif "yes" in text:
            if PENDING_HABIT_ACTION:
                action = PENDING_HABIT_ACTION
                PENDING_HABIT_ACTION = None
                if action == "open notepad":
                    open_notepad()
                elif action == "open browser":
                    webbrowser.open("https://www.google.com")
                elif action == "minimise all":
                    minimise_all()
                else:
                    speak("I know this habit but cannot execute it yet")
                active = False
                WAITING_FOR_COMMAND = False
                continue

            if PENDING_EMAIL and EMAIL_PIN_VERIFIED:
                log_security("SEND_EMAIL")
                try:
                    server = smtplib.SMTP("smtp.gmail.com", 587)
                    server.starttls()
                    server.login(config.EMAIL_USER, config.EMAIL_PASS)
                    server.send_message(PENDING_EMAIL)
                    server.quit()
                    speak("Email sent successfully")
                except Exception:
                    speak("I could not send the email")
                PENDING_EMAIL      = None
                EMAIL_PIN_VERIFIED = False
                active             = False
                WAITING_FOR_COMMAND = False
                command_handled    = True
                continue

            speak("There is nothing to confirm")
            active = False
            WAITING_FOR_COMMAND = False

        # ─────────────────────────────────────
        #  AI FALLBACK  (multi-approach reply)
        # ─────────────────────────────────────
        if active and should_call_ai(text, command_handled):

            if time.time() - LAST_AI_CALL_TIME < AI_MIN_GAP:
                speak("One moment...")
                active = False
                go_to_sleep()
                continue

            LAST_AI_CALL_TIME = time.time()
            print("[AI]: Processing request")

            ai_reply = ask_ai_multi(text, lang)
            time.sleep(0.8)  # slightly less wait than before

            if not ai_reply or len(ai_reply.strip()) < 5:
                speak("I did not get a clear answer. Please try again.")
            else:
                speak(ai_reply)
                add_to_context("User", text)
                add_to_context("JARVIS", ai_reply)

            active = False
            go_to_sleep()

        time.sleep(0.3)  # tighter loop than before (was 0.5)


# ─────────────────────────────────────────────
#  ENTRY POINT
# ─────────────────────────────────────────────
if __name__ == "__main__":
    import gui_dashboard
    threading.Thread(target=main, daemon=True).start()
    gui_dashboard.start_gui()