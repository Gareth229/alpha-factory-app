# Streamlit Alpha Factory

A research workspace for BRAIN research consultants. It runs on your own laptop, sends your alphas to BRAIN
through the official API with your own account, and keeps every result. Nothing is ever submitted without you.

## Start (Windows)

1. Unzip the folder somewhere permanent, for example `Documents\Streamlit Alpha Factory`.
2. Double-click **start.bat**. The first start checks your computer and installs what's missing:
   it uses your Python or Anaconda if you have one, and otherwise downloads Python just for this app.
   That takes 2 to 5 minutes once; later starts take seconds.
3. Your browser opens at **http://localhost:8501**. Keep the black window open while you work.
4. An **Alpha Factory** icon appears on your desktop and Start menu. Use it from then on: it opens the app in its
   own window and starts the engine if needed.

macOS or Linux: run `./start.sh` (needs Python 3.10+).

**Updates install themselves** (checked every 15 minutes; your data, queue and settings are kept).

## Phone and 24/7 server

- **Phone app**: System → Phone app. With free Tailscale on laptop and phone, install the app on your home screen
  and use it anywhere while the laptop is on.
- **Cloud server**: run the engine 24/7 (sims continue with the laptop off) on a small Ubuntu server, e.g. Oracle
  Cloud's free tier. One command:

  ```bash
  curl -fsSL https://raw.githubusercontent.com/Gareth229/alpha-factory-app/main/server/install.sh | bash
  ```

## First five minutes

The **Setup** page (left menu, System) walks you through it:

1. **Sign in to BRAIN** with your own email and password (face check if your account uses it).
   Your password is kept in Windows Credential Manager, never in a file.
2. **Connect an AI** (optional): Anthropic, OpenAI, Gemini, OpenRouter, Groq, DeepSeek, Mistral or NVIDIA.
   The AI settings page lists free tiers with links. Keys stay in Windows Credential Manager.
3. Pick a colour theme, set up the **Phone app** if you want it.

Then open the **Guide** page: it covers every screen, reading results, robust submissions, SuperAlphas,
Power Pool and the SPC hub.

## What's inside

- **Factory, Template sweep, PowerPool, Import**: four ways to fill the simulation queue.
- **Run and Results**: crash-safe runner with every gate scored; Robustness pack; Insights.
- **SuperAlpha**: selection and combo editor with a free preview.
- **SPC hub**: prompt builder and output checker for the Systematic Prediction Challenge.
- **BRAIN feed**: your announcements, competitions, theme datasets and the month's Power Pool theme.
- **Share**: HTML, Markdown or CSV reports for colleagues; your code stays private unless you include it.
- **Phone access**: open the app from your phone with a PIN (same Wi-Fi, or anywhere with Tailscale).

## Privacy

Everything runs on your computer with your own BRAIN account and your own AI key. The app has no server,
no analytics and no account of its own. Submissions are always manual.

Streamlit Alpha Factory · Developed by Dreams. Not affiliated with WorldQuant.
