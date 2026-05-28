web: python manage.py migrate --noinput && python manage.py seed_demo && gunicorn breathe_esg.wsgi --log-file -
