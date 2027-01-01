"""Relève — notifications sur le téléphone de la personne aidée via ntfy (https://ntfy.sh).

Le canal (topic) est dans le secret GitHub NTFY_TOPIC ; sans lui, rien n'est envoyé.
Règle : aucun nom de médicament ni détail de santé dans une notification (elles transitent par ntfy.sh).
"""
import json
import os
import urllib.request


def notifier(titre, message, priorite="default", tags=(), lien=None):
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return False
    corps = {"topic": topic, "title": titre, "message": message, "priority": {"min": 1, "low": 2, "default": 3,
             "high": 4, "urgent": 5}.get(priorite, 3), "tags": list(tags)}
    if lien:
        corps["click"] = lien
    try:
        urllib.request.urlopen(urllib.request.Request(
            os.environ.get("NTFY_SERVER", "https://ntfy.sh") + "/", data=json.dumps(corps).encode(),
            headers={"Content-Type": "application/json"}), timeout=10)
        return True
    except Exception as err:  # une notification ratée ne doit jamais bloquer le reste
        print("Notification ntfy non envoyée :", err)
        return False
