#!/bin/bash
set -euo pipefail

owner=${1:-${SUDO_USER:-$(id -un)}}
agent=${2:-${owner}agent}

sudo useradd -m -- "$agent"
sudo groupadd coder
sudo usermod -aG coder -- "$owner"
sudo usermod -aG coder -- "$agent"
