# TopicMap

Free tool: upload keyword data (Search Console, Ahrefs, Semrush, etc.) and enter a website to get a topic cluster plan for US search. A focus keyword is optional.

## Run locally
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Deploy
Render: **New → Blueprint**, pick this repo. It uses `render.yaml`.
