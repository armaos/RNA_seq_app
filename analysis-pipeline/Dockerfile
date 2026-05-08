# Vectorlabs pipeline + Batch adapter: Python 3.10, conda for Trinity/RSEM/BLAST/bowtie2/seqtk
FROM continuumio/miniconda3:latest

# Install system deps
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ make curl ca-certificates samtools \
    && rm -rf /var/lib/apt/lists/*

# Create conda env with Python 3.10 and bioinformatics tools
RUN conda create -n vec python=3.10 -y \
    && conda install -n vec -c conda-forge -c bioconda -y \
    trinity \
    rsem \
    blast \
    bowtie2 \
    seqtk \
    && conda clean -afy

# Force Trinity to use system samtools to avoid conda ncurses/tinfo warnings
RUN ln -sf /usr/bin/samtools /opt/conda/envs/vec/bin/samtools \
    && /opt/conda/envs/vec/bin/samtools --version

# Use the conda env by default
ENV PATH="/opt/conda/envs/vec/bin:$PATH"

WORKDIR /app

# Python deps (pip in conda env)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Vectorlabs package and Batch adapter
COPY vectorlabs_pipeline ./vectorlabs_pipeline
COPY batch_main.py .

ENV PYTHONPATH=/app

CMD ["python", "batch_main.py"]
