# 🎮 Gaming Laptop Deals Alert Bot

A high-performance, secure, and 100% free gaming laptop deal monitoring bot. It crawls real-time deal data from [gaminglaptop.deals](https://gaminglaptop.deals/) across multiple countries in parallel, applies intelligent filters (by target INR price range, brands, models, and discount thresholds), and sends rich-media alerts to Telegram and text alerts to WhatsApp.

---

## ✨ Key Premium Features

*   **🎛️ Interactive Settings Dashboard**: Control all bot configurations directly from Telegram! Uses dynamic inline keyboard menus to let you toggle notification channels, modify price ranges, update brand/model filters, and adjust check intervals on the fly.
*   **🕷️ Dynamic Metadata Scraping**: Parses live deals from `gaminglaptop.deals` to discover brand names, laptop models, and pricing details.
*   **⚡ Parallel Multithreaded Scraping**: Scrapes multiple countries concurrently using thread pools (`ThreadPoolExecutor`) for near-instant checks and zero delay.
*   **📉 Minimum Discount Threshold Filter**: Set a minimum discount percentage (e.g., only alert for deals with ≥ 10% discount) to filter out minor price drops and highlight the absolute best bargains.
*   **🔇 Active / Muted Channels Control**: Easily toggle global notifications, or selectively mute/unmute Telegram and WhatsApp notification channels independently without restarting the bot.
*   **📊 Smart Commands**:
    *   `/rates` - Displays live exchange rates used for INR currency conversion.
    *   `/bestdeals` - Generates a curated digest of top discounts currently available.
    *   `/status` - Returns real-time health metrics including uptime, scraper statistics, memory usage, and check history.
*   **🛒 "Buy Now" Deal Buttons**: Every Telegram deal alert includes a rich inline button that takes you directly to the retailer's checkout page.

---

## 🛠️ Step-by-Step Telegram Bot Creation Guide

To use the Telegram integration, you need to create a bot, get an API token, and retrieve your User/Chat ID:

1.  **Create your Bot with `@BotFather`**:
    *   Open Telegram and search for the verified [BotFather](https://t.me/BotFather) account.
    *   Start a chat and send the `/newbot` command.
    *   Follow the prompts to name your bot and choose a unique username ending in `bot` (e.g., `MyLaptopDealsBot`).
    *   BotFather will reply with your HTTP API **Token** (e.g., `123456789:ABCdefGhIJK...`). Save this securely.

2.  **Get Your Chat ID & User ID**:
    *   Search for `@userinfobot` on Telegram and send it a message.
    *   The bot will reply with your numeric **ID** (e.g., `987654321`).
    *   Configure this ID as:
        *   `TELEGRAM_CHAT_ID`: The channel or chat where deal alerts will be posted.
        *   `TELEGRAM_USER_ID`: Your personal Telegram ID, which acts as a security gate to restrict administrative and settings dashboard commands to the bot owner only.

---

## 💻 Local Setup & Running Instructions

Follow these instructions to run the bot locally:

### 1. Prerequisites
*   Python 3.10 or higher.
*   `pip` package manager.

### 2. Setup Virtual Environment
It is highly recommended to run the bot within a virtual environment:
```bash
# Clone or navigate to the directory
cd Deals_Monitor

# Create a virtual environment
python -m venv .venv

# Activate the virtual environment
# On Windows (PowerShell):
.venv\Scripts\Activate.ps1
# On Windows (CMD):
.venv\Scripts\activate.bat
# On macOS/Linux:
source .venv/bin/activate
```

### 3. Install Dependencies
Install the required packages:
```bash
pip install -r requirements.txt
```

### 4. Configure Environment Variables
1.  Copy the template file `.env.example` to create your local `.env` configuration file:
    ```bash
    cp .env.example .env
    ```
2.  Open the newly created `.env` file and fill in your details:
    *   `TELEGRAM_TOKEN`: Your bot API token from BotFather.
    *   `TELEGRAM_CHAT_ID` / `TELEGRAM_USER_ID`: Your Telegram IDs.
    *   `WHATSAPP_NUMBER`: Your phone number with country code (e.g., `+919876543210`).
    *   `CALLMEBOT_APIKEY`: Your CallMeBot API key. (To get one, add `+34 623 78 64 49` to contacts, and send WhatsApp message: `I allow callmebot to send me messages`).
    *   `CRON_TOKEN`: A custom alphanumeric secret (e.g., `DealsSecurePass998`) to secure the webhook endpoints.
    *   `APP_URL`: Leave blank for local runs.

### 5. Start the Bot
Run the bot script:
```bash
python bot.py
```
To test locally, you can hit the status or check endpoints:
*   **Status Endpoint**: `http://localhost:5000/status`
*   **Trigger Scraping**: `http://localhost:5000/check-now?token=YOUR_CRON_TOKEN`

---

## ☁️ Free Cloud Deployment (e.g., Render)

Deploy your bot to Render's free tier for 24/7 autonomous monitoring.

### 1. Push to GitHub
Ensure you push the repository to GitHub. Crucially, verify that your `.env` and `config.json` files are **not** pushed to GitHub (they must be ignored by `.gitignore`).

### 2. Create Render Web Service
1.  Log in to the [Render Dashboard](https://dashboard.render.com/) and click **New > Web Service**.
2.  Connect your GitHub repository containing the bot.
3.  Configure the service settings:
    *   **Runtime**: `Python`
    *   **Build Command**: `pip install -r requirements.txt`
    *   **Start Command**: `python bot.py`
    *   **Instance Type**: `Free`
    > [!IMPORTANT]
    > Do **not** use WSGI servers like `gunicorn` for the start command. Running the bot directly using `python bot.py` is required, as it starts the Flask web server alongside background threads for Telegram polling, interval scheduling, and the self-ping keep-alive daemon.

### 3. Configure Environment Variables on Render
Go to the **Environment** tab in your Render Web Service dashboard and add the following keys matching your `.env` values:
*   `TELEGRAM_TOKEN`
*   `TELEGRAM_CHAT_ID`
*   `TELEGRAM_USER_ID`
*   `WHATSAPP_NUMBER`
*   `CALLMEBOT_APIKEY`
*   `CRON_TOKEN`
*   `APP_URL` (Set this to your web service's public Render URL, e.g., `https://deals-monitor-bot.onrender.com`)

### 4. Enable Self-Ping Keep-Alive
Render's free tier spins down web services after 15 minutes of inactivity. To prevent this:
1.  Set the `APP_URL` environment variable to your deployment's public URL.
2.  The bot automatically launches a background thread that pings `APP_URL/status` every 14 minutes.
3.  This periodic self-ping keeps the web service active 24/7 without needing external cron jobs.
