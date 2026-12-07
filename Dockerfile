FROM apache/airflow:3.3.2-python3.14

COPY --chown=airflow:root . /opt/project

RUN pip install --no-cache-dir \
        "apache-airflow==${AIRFLOW_VERSION}" \
        --constraint "${HOME}/constraints.txt" \
        /opt/project \
    && pip check