#!/usr/bin/env bash
# Lance llama-server avec le modèle de discussion choisi (MODELE, voir chat.env).
# Échantillonnage par modèle : valeurs officielles des fiches ( Liquid, Qwen, Mistral, Google ),
# voir SUIVI.md. Ne pas réajouter de température côté client : elle écraserait ces valeurs.
MODELE="$HOME/chat/models/${MODELE:-Qwen3.5-2B-Q4_K_M.gguf}"
case "$MODELE" in
    *gemma*)     CHARGEMENT=mmap
                 ECHAN="--temp 1.0 --top-p 0.95 --top-k 64" ;;          # Gemma 4 : config officielle, toutes tâches
    *LFM*)       CHARGEMENT=none
                 ECHAN="--temp 0.1 --top-k 50 --repeat-penalty 1.1" ;;  # LFM3 : réglage général (chat, agents)
    *Qwen*)      CHARGEMENT=none
                 ECHAN="--temp 0.7 --top-k 20 --presence-penalty 1.0" ;; # Qwen3.5 : officiel 1.0/2.0 trop erratique en discussion, temp rabaissée
    *Ministral*) CHARGEMENT=none
                 ECHAN="--temp 0.1" ;;                                   # Ministral 3 Instruct : < 0.1 recommandé
    *)           CHARGEMENT=none
                 ECHAN="" ;;
esac
exec "$HOME/llama.cpp/build/bin/llama-server" -m "$MODELE" --alias discussion --host 127.0.0.1 --port "${PORT:-8883}" \
    -c 4096 --parallel 1 -t 4 --poll 0 --jinja --reasoning off --load-mode "$CHARGEMENT" --cache-ram 0 $ECHAN
