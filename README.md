# mydoktos backend (v0.1)

Django + Django REST framework. One Django app per platform module under `apps/`.

## Run locally
```
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export DJANGO_DEBUG=1            # dev only; SMS codes print to the console
python manage.py migrate
python manage.py createsuperuser # phone number + password
python manage.py runserver
```
API docs: http://localhost:8000/api/docs/

## Run the tests
```
DJANGO_DEBUG=1 python manage.py test apps
```

## What exists
- Phone-number OTP login with JWT (`/api/auth/otp/request/`, `/api/auth/otp/verify/`).
- Patient API with care-relationship access rules (`apps/patients/access.py`) and audit logging.
- All 37 schema models, one app per module, with migrations.

## Security notes before real patient data
- Field-level encryption for fields marked ENCRYPT (NIN, insurance member ID) is not built yet.
- Replace the console SMS backend with a real provider.
- Add MFA for staff accounts that use the admin console.
- Clinical models are deliberately not registered in the Django admin.
- Support and admin roles see no clinical data; a logged break-glass flow is not built yet.
- Behind a proxy, make sure REMOTE_ADDR is the real client IP (used for throttling and audit).
