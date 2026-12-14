FROM python:3.12-slim
WORKDIR /srv
RUN pip install --no-cache-dir Flask>=3.0 waitress>=3.0
COPY app.py posts.json ./
ENV MUSICALLY_DATA=/data
CMD ["python", "app.py"]
