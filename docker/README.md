# FermPlot Docker Deployment

## Quick Start

1. Build and run all services:
   ```bash
   docker-compose up --build
   ```

2. Access the application:
   - Frontend: http://localhost:3000
   - Backend API: http://localhost:8000

## Development Mode

For development with hot reload:
```bash
docker-compose -f docker-compose.yml -f docker-compose.override.yml up --build
```

## Production Deployment

1. Copy environment template:
   ```bash
   cp .env.example .env
   ```

2. Update environment variables in `.env`

3. Deploy:
   ```bash
   docker-compose up -d --build
   ```

## Data Persistence

- Database: `fermplot_data` volume
- Uploaded files: `fermplot_uploads` volume

## Health Checks

The backend includes health checks. Check status:
```bash
docker-compose ps
```

## Troubleshooting

- View logs: `docker-compose logs [service]`
- Rebuild: `docker-compose up --build --force-recreate`
- Clean volumes: `docker-compose down -v`