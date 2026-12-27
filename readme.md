# 💼 Job Application Tracker

![Python](https://img.shields.io/badge/Python-3.13-blue?logo=python)
![Django](https://img.shields.io/badge/Django-5.2.7-green?logo=django)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18-blue?logo=postgresql)
![Bootstrap](https://img.shields.io/badge/Bootstrap-5-purple?logo=bootstrap)
![License](https://img.shields.io/badge/License-MIT-yellow)

A modern **Job Application Tracker** built with **Django**, **PostgreSQL**, and **Bootstrap 5** that helps job seekers organize and manage their job search efficiently.

Instead of maintaining spreadsheets, this application provides a centralized dashboard to track job applications, resumes, interviews, recruiters, and application progress.

---

## ✨ Features

- 🔐 User Authentication (Register, Login, Logout)
- 👤 User Profile Management
- ➕ Add, Edit & Delete Job Applications
- 📄 Resume Upload (PDF, DOC, DOCX)
- 📅 Interview & Follow-up Tracking
- 📊 Interactive Dashboard with Charts
- 🔍 Search & Filter Applications
- 📍 Job Location Tracking
- 💰 Salary Tracking
- 🔗 Job Posting Links
- 👨‍💼 Recruiter Information
- 📝 Personal Notes
- 📱 Responsive Bootstrap UI
- 🗄 PostgreSQL Database
- 🤖 Optional scheduled job discovery and resume-based recommendations

---

## 🛠 Tech Stack

### Backend
- Python 3
- Django 5.2.7

### Frontend
- HTML5
- CSS3
- Bootstrap 5
- Bootstrap Icons
- Chart.js

### Database
- PostgreSQL

### Other
- Pillow
- python-dotenv
- Celery and Redis for optional background job discovery

---

## 📂 Project Structure

```
JOB_TRACKER/
│
├── accounts/
├── applications/
├── job_tracker/
├── media/
├── static/
├── templates/
│
├── manage.py
├── requirements.txt
├── README.md
└── .env
```

---

## 🚀 Installation

Clone the repository

```bash
git clone https://github.com/initShivam/jobTracker.git
```

Go to the project

```bash
cd jobTracker
```

Create a virtual environment

```bash
python -m venv venv
```

Activate it

### Windows

```bash
venv\Scripts\activate
```

Install dependencies

```bash
pip install -r requirements.txt
```

Create a `.env` file

```env
SECRET_KEY=your_secret_key

DEBUG=True

BREVO_API_KEY=xkeysib-your_api_key
DEFAULT_FROM_EMAIL="Nexaris <verify@your-verified-domain.com>"
PUBLIC_BASE_URL=https://your-app.onrender.com

DB_NAME=jobTracker
DB_USER=postgres
DB_PASSWORD=your_password
DB_HOST=localhost
DB_PORT=5433
```

Run migrations

```bash
python manage.py migrate
```

Create a superuser

```bash
python manage.py createsuperuser
```

Start the server

```bash
python manage.py runserver
```

Open:

```
http://127.0.0.1:8000/
```

---

## 📸 Screenshots

### Landing Page

(Add Screenshot)

### Dashboard

(Add Screenshot)

### Applications

(Add Screenshot)

### Profile

(Add Screenshot)

---

## 🔮 Future Enhancements

- Email Interview Reminders
- Resume Preview
- Calendar Integration
- Export to Excel/PDF
- Dark Mode
- Email Notifications
- Analytics Dashboard
- Application Timeline

## 🤖 Automatic Job Discovery

The automatic provider synchronization and recommendation workflow is documented
in [`AUTOMATIC_JOB_DISCOVERY.md`](AUTOMATIC_JOB_DISCOVERY.md). It uses Celery
and Redis only when `JOB_DISCOVERY_ENABLED=True`; manual refresh remains
available and no application is ever submitted automatically.

---

## 👨‍💻 Author

**Shivam Singh**

GitHub:
https://github.com/initShivam

LinkedIn:
(Add LinkedIn Profile)

---

## 📄 License

This project is licensed under the MIT License.
