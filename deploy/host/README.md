# Hôte d'exécution dédié (document HFT §5)

Cible : un serveur Linux bare metal dédié (OCI BM.Standard3.64, AWS c6in.metal ou équivalent),
avec GRUB et systemd, et de préférence une carte réseau avec horloge matérielle PTP. Aucun serveur
n'est loué : il faut le compte et l'accord de Roi.

1. `deploy/host/tune_host.sh` : à sec, affiche chaque changement.
2. `sudo deploy/host/tune_host.sh --apply [--isolate 2-15] [--hugepages-2m 1024]`, puis redémarrer.
3. `poetry run python -I scripts/check_host.py --strict` : chaque point doit être PASS.
4. Avec PTP, mettre `require_kernel_sync: true` dans `config/risk_limits.yaml` (fichier gardé :
   régénérer le manifeste avec `bash scripts/guard_manifest.sh`).
5. Lancer la boucle sur un cœur isolé : `scripts/run_paper.py --cpu 3`.

Le script refuse de tourner dans un conteneur, sur moins de 4 CPU, ou en `--apply` sans root.
Il garde les CPU 0 et 1 pour le noyau et les interruptions.
