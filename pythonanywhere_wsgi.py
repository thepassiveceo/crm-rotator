import os
import sys

# PythonAnywhere WSGI entry point for the CRM + short-link rotator.
# The web app's working directory is the folder holding this file
# (see DEPLOY.md); adjust the path below if the app lives elsewhere.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Secrets: the Web tab may not offer an "Environment variables" section
# on every account. If it does not, set them here instead — before the
# `from app import app` line below — and reload the web app. Fill in
# your own values; never paste them into chat, never commit them.
#
# os.environ["SECRET_KEY"] = "<a long random value>"
# os.environ["ELEVENLABS_WEBHOOK_SECRET"] = "<secret from the ElevenLabs dashboard>"
# os.environ["HANDOFF_TOKEN"] = "<a long random value you also give the poller>"
# os.environ["HELPDESK_AGENT_ID"] = "<your ElevenLabs help-desk agent's ID>"

from app import app as application  # noqa: E402
