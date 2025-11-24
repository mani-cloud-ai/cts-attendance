# -------------------------------------------------------------
# Dockerfile for Flask Attendance App (Hugging Face Deployment)
# -------------------------------------------------------------
    FROM python:3.10-slim

    # Set working directory
    WORKDIR /app
    
    # Install OS dependencies
    RUN apt-get update && apt-get install -y build-essential && rm -rf /var/lib/apt/lists/*
    
    # Copy project files into container
    # This includes templates/, static/, and other code
    COPY . /app
    
    # Install Python dependencies
    RUN pip install --no-cache-dir -r requirements.txt
    
    # Expose port expected by Hugging Face
    EXPOSE 7860
    
    # Set environment variables
    ENV PORT=7860
    ENV HOST=0.0.0.0
    ENV FLASK_ENV=production
    
    # Start Flask app with Gunicorn
    CMD ["gunicorn", "-b", "0.0.0.0:7860", "app:app"]