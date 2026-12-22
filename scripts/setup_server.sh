#!/usr/bin/env bash
# Install or update the desk on a fresh Ubuntu 24.04 server in an Indian region.
# Run from the checkout: sudo bash scripts/setup_server.sh desk.example.in
# Secrets are typed at the prompts and stay in .env on this server.
set -euo pipefail
domain="${1:?Give the domain that points at this server}"
cd "$(dirname "$0")/.."
umask 077

command -v docker >/dev/null || { apt-get update && apt-get install -y docker.io docker-compose-v2; }
command -v unzip >/dev/null || apt-get install -y unzip

mkdir -p private/models
model=https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf
[ -f private/models/local.gguf ] || curl -fL --retry 3 -o private/models/local.gguf "$model"
echo "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db  private/models/local.gguf" | sha256sum -c

if [ ! -d private/pack ]; then
  read -rp "Link to the claims pack zip: " pack
  curl -fL --retry 3 -o private/pack.zip "$pack"
  unzip -q private/pack.zip -d private/unpacked
  mv "$(dirname "$(find private/unpacked -name claims_index.json | head -1)")" private/pack
fi
# The containers run as an ordinary user and only read these folders.
chmod 755 private && chmod -R a+rX private/models private/pack

if [ ! -f .env ]; then
  read -rp "Sandbox username: " soap_user
  read -rsp "Sandbox password: " soap_password; echo
  read -rsp "Password for the officer login: " officer_password; echo
  read -rp "Hosted reader address, or Enter for the local model: " reader_url
  reader_key= reader_role= reader_model= vision=false
  if [ -n "$reader_url" ]; then
    read -rp "Hosted model name: " reader_model
    read -rp "AWS role to borrow, or Enter to type a key: " reader_role
    [ -n "$reader_role" ] || { read -rsp "Hosted reader key: " reader_key; echo; }
    vision=true
  fi
  # Single quotes keep Compose from expanding a $ inside a password.
  cat > .env <<SETTINGS
SITE_DOMAIN='$domain'
PUBLIC_BASE_URL='https://$domain'
SOAP_USER='$soap_user'
SOAP_PASSWORD='$soap_password'
OFFICER_PASSWORD='$officer_password'
EVAL_HOOK_ENABLED=true
LLM_ENABLED=true
READER_URL='$reader_url'
READER_MODEL='$reader_model'
READER_KEY='$reader_key'
READER_ROLE='$reader_role'
VISION_ENABLED=$vision
SOAP_WRITES=false
POLICY_DIR=./private/pack/policies
PACK_DIR=./private/pack
MODEL_DIR=./private/models
READER_THREADS=$(nproc)
SETTINGS
fi

docker compose --profile reader --profile public up --build --wait --wait-timeout 900 -d
# Read every policy limit now, so the first claim does not wait for it.
docker compose exec -T desk python -m scripts.check_reader
if [ ! -f private/history-loaded ]; then
  docker compose --profile history run --rm history
  touch private/history-loaded
fi
curl -fsS --retry 10 --retry-all-errors --retry-delay 6 "https://$domain/health"
echo " · Desk is live at https://$domain"
