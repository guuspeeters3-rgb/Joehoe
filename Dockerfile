FROM mcr.microsoft.com/playwright/python:v1.49.0-noble
WORKDIR /app
COPY vinted_auto_poster.py /app/vinted_auto_poster.py
ENV PORT=10000
EXPOSE 10000
CMD ["python", "vinted_auto_poster.py"]
