#!/bin/zsh
set -euo pipefail

cd ~/MS_New_BA
source .venv/bin/activate

python meta_insights_pipeline.py --use-chrome --download-only
python meta_insights_pipeline.py --upload-only --upload-drive --drive-only --drive-folder-id "YOUR_GOOGLE_ID"
