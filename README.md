# TopicMap

Free tool: enter a website and a keyword and get a topic cluster plan for US search. You can optionally upload keyword data to sharpen it.

## Run locally
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Deploy
Render: **New → Blueprint**, pick this repo. It uses `render.yaml`.
