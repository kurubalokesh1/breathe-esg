import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'breathe_esg.settings')
django.setup()

from django.contrib.auth.models import User
from ingestion.models import Client

# Create demo analyst user
if not User.objects.filter(username='analyst').exists():
    User.objects.create_superuser('analyst', 'analyst@breatheesg.com', 'demo1234')
    print("Created user: analyst / demo1234")

# Create demo client
if not Client.objects.filter(name='Acme Manufacturing').exists():
    Client.objects.create(name='Acme Manufacturing', timezone='Asia/Kolkata')
    print("Created client: Acme Manufacturing")

print("Seed complete.")
