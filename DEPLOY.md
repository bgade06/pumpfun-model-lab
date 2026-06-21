# Deploying the collector (Oracle Cloud free tier)

The system needs to run **24/7** to accumulate labeled data. Oracle Cloud's
always-free **ARM VM** is a $0 always-on host that handles this easily. The whole
stack runs in Docker; nothing is exposed publicly (you reach the dashboard over an
SSH tunnel).

## 1. Create the VM

- Oracle Cloud → Compute → Instances → Create.
- Shape: **VM.Standard.A1.Flex** (Ampere ARM, always-free). 2 OCPU / 12 GB RAM is
  plenty; attach ~50–100 GB boot volume.
- Image: **Ubuntu 22.04**.
- Save the SSH key. Note the public IP.

You do **not** need to open any ingress ports — the app binds to localhost only.

## 2. Install Docker

```bash
ssh ubuntu@<VM_IP>
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-plugin git
sudo usermod -aG docker $USER && newgrp docker
```

## 3. Get the code and configure

```bash
git clone https://github.com/Rayan-Tarar/Crypto-Bot.git
cd Crypto-Bot
cp backend/.env.example backend/.env
nano backend/.env
```

Set in `backend/.env` (DB/Redis URLs are overridden by compose — leave them):

```bash
INGESTION_ENABLED=true            # launches + migrations
RPC_TRADE_INGESTION_ENABLED=true  # free on-chain trades (public RPC)
# Leave HELIUS_API_KEY blank — Helius free tier can't sustain pump.fun volume.
TRADING_MODE=paper
```

## 4. Launch

```bash
docker compose up -d --build
```

This builds the backend + dashboard, starts Postgres/Redis, runs `alembic upgrade
head`, and begins collecting. Everything is `restart: unless-stopped`, so it
survives crashes and reboots.

## 5. Verify

```bash
docker compose ps
docker compose logs -f backend         # watch ingestion + "model snapshot" lines
curl -s localhost:8000/dashboard/summary
curl -s localhost:8000/feed/rpc        # watched_tokens, trades stored, bytes
```

## 6. View the dashboard (SSH tunnel — nothing is public)

From your laptop:

```bash
ssh -L 8501:127.0.0.1:8501 ubuntu@<VM_IP>
```

Then open <http://localhost:8501>. The **Model Performance → Edge over time** panel
is what to watch as data accumulates.

## What to expect

- Graduations arrive ~8/hr; after ~3 days you'll have a few hundred positive labels
  with trade features — enough to judge whether the graduation model has real edge.
- Disk stays bounded: trade events carry no redundant payload and are pruned after
  `TRADE_EVENT_RETENTION_DAYS` (default 30).
- Update later with `git pull && docker compose up -d --build`.

---

# Alternative: DigitalOcean (no capacity lottery)

Oracle's free ARM is often "out of capacity." DigitalOcean has none of that, and new
accounts get **$200 credit for 60 days** — enough to run the whole validation for $0.

1. **Create a Droplet:** Ubuntu 22.04, **Basic / Regular, 2 GB RAM** ($12/mo, free under
   the credit). Add your SSH key (or set a password). Note the IP.
2. **SSH in and install Docker:**
   ```bash
   ssh root@<DROPLET_IP>
   apt-get update && apt-get install -y docker.io docker-compose-plugin git
   ```
3. **Deploy** (same as above):
   ```bash
   git clone https://github.com/Rayan-Tarar/Crypto-Bot.git && cd Crypto-Bot
   cp backend/.env.example backend/.env && nano backend/.env   # set the 3 flags
   docker compose up -d --build
   ```
4. **View the dashboard** via SSH tunnel: `ssh -L 8501:127.0.0.1:8501 root@<DROPLET_IP>`
   → open <http://localhost:8501>.

Same `.env` flags as the Oracle section: `INGESTION_ENABLED=true`,
`RPC_TRADE_INGESTION_ENABLED=true`, `HELIUS_API_KEY` blank.
