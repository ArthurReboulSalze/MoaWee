#!/usr/bin/env bash
# Starts llama-server with the chosen chat model (MODELE, see chat.env).
# Sampling per model: the official values of Liquid, Qwen, Mistral and Google. A temperature sent by
# the client would replace them.
MODELE="$HOME/chat/models/${MODELE:-Qwen3.5-2B-Q4_K_M.gguf}"
# Cores, measured on the Orange Pi (21/12/2026): reading the request gains from all of them (-tb), but
# writing the answer is held back by the memory and slows down beyond 2 (Ministral: 6).
ECRITURE=2
case "$MODELE" in
    *gemma*)     CHARGEMENT=mmap
                 ECHAN="--temp 1.0 --top-p 0.95 --top-k 64" ;;          # Gemma 4: official, every task
    *LFM*)       CHARGEMENT=none
                 ECHAN="--temp 0.1 --top-k 50 --repeat-penalty 1.1" ;;  # LFM3: general setting (chat, agents)
    *Qwen*)      CHARGEMENT=none
                 ECHAN="--temp 0.7 --top-k 20 --presence-penalty 1.0" ;; # Qwen3.5: the official 1.0/2.0 is too erratic for chat
    *Ministral*) CHARGEMENT=none
                 ECRITURE=6
                 ECHAN="--temp 0.1" ;;                                   # Ministral 3 Instruct: below 0.1 recommended
    *)           CHARGEMENT=none
                 ECHAN="" ;;
esac
exec "$HOME/llama.cpp/build/bin/llama-server" -m "$MODELE" --alias discussion --host 127.0.0.1 --port "${PORT:-8883}" \
    -c 4096 --parallel 1 -t "${CHAT_THREADS:-$ECRITURE}" -tb "$(nproc)" --poll 0 --jinja --reasoning off --load-mode "$CHARGEMENT" --cache-ram 0 $ECHAN
