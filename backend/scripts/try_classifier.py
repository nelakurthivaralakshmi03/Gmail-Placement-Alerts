"""Test the AI (Groq) part alone (no Gmail/Telegram needed). Usage: python scripts/try_classifier.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import classifier, telegram
from app.gmail import Email

SAMPLES = [
    Email("1", "Acme Careers <careers@acme.com>", "Online Assessment - Acme Corp",
          "", "Dear candidate, you are shortlisted for the SDE role. Please complete the coding test on "
              "12 December 2026 between 10:00 AM and 12:00 PM IST. Link: https://assess.acme.com/t/abc123. "
              "Keep your ID card ready. Webcam must stay on."),
    Email("2", "Acme Careers <careers@acme.com>", "Your application update",
          "", "Thank you for applying. Unfortunately we will not be moving forward with your application."),
    Email("3", "Coursera <no-reply@coursera.org>", "50% off courses this weekend", "", "Learn Python today!"),
]

for e in SAMPLES:
    r = classifier.classify(e)
    print("=" * 60)
    print(f"Subject: {e.subject}\nNotify: {r.notify}  Category: {r.category}")
    if r.notify:
        print(telegram.format_message(e, r))
