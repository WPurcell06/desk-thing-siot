# Desk forecaster + desk history on the NAS (Dockge stack "desk-forecaster").
# Same library versions as the Mac venv the models were trained in (a pickled random forest needs the same sklearn).
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/London
WORKDIR /app
RUN pip install --no-cache-dir scikit-learn==1.9.1 joblib==1.6.0 pandas==3.1.2 numpy==2.5.5 pymongo==4.20.2 pyarrow tzdata
COPY app/ ./
COPY seed/ /seed/
CMD ["python", "run.py"]
