# Security Controls

## Secure Resume Download

### Implementation
- **Location**: `applications/views.py` - `resume_download_view()`
- **Security Features**:
  1. `@login_required` decorator - Enforces user authentication
  2. User data isolation - Only returns resume if `user=request.user`
  3. Silent 404 for missing/non-existent resumes (no information disclosure)
  4. HTTP `Content-Disposition: attachment` - Forces download, prevents preview
  5. Uses `os.path.basename()` - Prevents path traversal attacks

### URL Protection
```python
@login_required
def resume_download_view(request, pk):
    application = get_object_or_404(JobApplication, pk=pk, user=request.user)
    if not application.resume:
        raise Http404("No resume uploaded for this application.")
    filename = os.path.basename(application.resume.name)
    response = FileResponse(application.resume.open("rb"), as_attachment=True)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
```

### Why This Is Secure

1. **Authentication Required**: Users cannot download resumes without logging in
2. **Data Isolation**: User A cannot download User B's resumes (isolation via queryset)
3. **404 Not Found**: If resume doesn't exist, returns 404 (same status for missing vs unauthorized)
4. **Filename Sanitization**: Uses basename to prevent directory traversal attacks
5. **Attachment Mode**: Files are downloaded, not opened in browser (prevents XSS)

### Testing Coverage
Tests fully cover:
- Anonymous users redirected to login (302)
- Owners can download resumes (200)
- Other users get 404 (not 403)
- Missing resumes return 404
- Non-existent applications return 404

---

## File Upload Validation

### Implementation
- **Location**: `applications/forms.py` - `JobApplicationForm.clean_resume()`
- **Security Features**:
  1. File extension whitelist (.pdf, .doc, .docx only)
  2. File size limit (5 MB)
  3. Server-side validation (client validation can be bypassed)

### Validation Code
```python
def clean_resume(self):
    resume = self.cleaned_data.get("resume"

    if not resume:
        return resume

    allowed_extensions = [
        ".pdf",
        ".doc",
        ".docx",
    ]

    extension = os.path.splitext(
        resume.name
    )[1].lower()

    if extension not in allowed_extensions:
        raise forms.ValidationError(
            "Only PDF, DOC and DOCX files are allowed."
        )

    if resume.size > 5 * 1024 * 1024:
        raise forms.ValidationError(
            "Resume size cannot exceed 5 MB."
        )

    return resume
```

### Why This Is Secure

1. **Extension Whitelist**: Only allows specific extensions (.exe, .sh, .html, etc. are blocked)
2. **Size Limit**: Prevents DoS attacks with very large files (5 MB limit)
3. **Server-Side**: Django validates on server, not just browser
4. **User Feedback**: Clear error messages for failed uploads

### Testing Coverage
Full test suite validates:
- Valid PDFs are accepted (200/302 response)
- Invalid extensions (.exe, .html, etc.) are rejected with error
- Oversize files (>5 MB) are rejected with error
- Applications are not created for invalid uploads

---

## SECRET_KEY Handling

### Current State
**Development (`.env`)**: Plain text secret key (acceptable for local development)

**Production**: Secret key must be set via environment variable

### Security Recommendations

#### 1. Generate Secure Key
```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Output example:
```
6(3gijuoc=hvq5j^enlyts^l2qe^-*jup&#bzgw!mr)8k)cgo&
```

#### 2. Use Environment Variable
```bash
# .env or Railway environment variables
SECRET_KEY=your_cryptographically_secure_random_string
```

#### 3. NEVER Commit SECRET_KEY
`.env` and `*.key` files are already in `.gitignore`

#### 4. Production Rotation
Rotate SECRET_KEY periodically (monthly) by:
1. Generate new key
2. Update environment variable
3. Restart services
4. Invalidate all session cookies

---

## CSRF Protection

### Implementation
- **Location**: `accounts/views.py` - `UserLogoutView`
- **Security Features**:
  1. POST-only logout (GET returns 405)
  2. Django CSRF middleware active
  3. CSRF cookies set in production

### Code
```python
class UserLogoutView(LogoutView):
    http_method_names = ["post"]  # Only allow POST

    next_page = reverse_lazy("landing")

    def get(self, request, *args, **kwargs):
        # Disallow GET to prevent CSRF bypass
        return HttpResponseNotAllowed(["POST"])
```

### Why This Is Secure

1. **POST-Only**: Logout requires POST method (prevents CSRF bypass via GET)
2. **HTTP 405**: GET request returns `Method Not Allowed` (prevents information disclosure)
3. **CSRF Middleware**: Protects all forms from CSRF attacks

### Testing Coverage
Tests verify:
- GET request returns 405 (not 403, not 400)
- POST request successfully logs out (302 to landing)

---

## Database TLS/SSL

### Implementation
- **Location**: `job_tracker/settings.py` - DATABASE configuration
- **Security Features**:
  1. SSL mode automatically configured for remote servers
  2. `sslmode="require"` for Railway/remote databases
  3. `sslmode="disable"` for local development

### Configuration
```python
# Auto-detect database type
default_sslmode = "disable"
if DB_HOST in ("localhost", "127.0.0.1"):
    default_sslmode = "disable"
else:
    default_sslmode = "require"

DATABASES = {
    "default": {
        "ENGINE": DB_ENGINE,
        "NAME": DB_NAME,
        "USER": DB_USER,
        "PASSWORD": DB_PASSWORD,
        "HOST": DB_HOST,
        "PORT": DB_PORT,
        "OPTIONS": {
            "sslmode": DB_SSLMODE,
        }
    }
}
```

### Why This Is Secure

1. **SSL in Transit**: Database credentials and data encrypted in network transmission
2. **Automatic Configuration**: No manual SSL setup required
3. **Development/Friendly**: Local connections can be insecure (for development convenience)
4. **Production-Strict**: Remote/cloud databases require SSL encryption

---

## HTTPS Configuration

### Production Setup
Railway load balancer handles HTTPS:
- All connections to Railway are proxied as HTTPS
- Load balancer adds `X-Forwarded-Proto: https` header
- Django is configured to trust this header

### Django Settings
```python
DEBUG = os.getenv("DEBUG", "False").lower() in ("true", "1", "yes")

# Only enforce HTTPS in production
SECURE_SSL_REDIRECT = os.getenv("SECURE_SSL_REDIRECT", "True").lower() in ("true", "1", "yes")

# Proxy settings for Railway
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = os.getenv("SECURE_HSTS_INCLUDE_SUBDOMAINS", "False").lower() in ("true", "1", "yes")
    SECURE_HSTS_PRELOAD = os.getenv("SECURE_HSTS_PRELOAD", "False").lower() in ("true", "1", "yes")
```

### Why This Is Secure

1. **Session Security**: Cookies marked secure (only sent over HTTPS)
2. **CSRF Cookie Security**: CSRF tokens in secure cookies
3. **HSTS**: HTTP Strict Transport Security (forces HTTPS for 1 year)
4. **Load Balancer Integration**: Railway proxy validates TLS certificates

---

## Common Security Issues (Already Fixed)

### Before → After

1. **Resume Download Exposure**
   - ❌ Before: Resume URL accessible at `/media/resumes/...` (public)
   - ✅ After: URL protected by `@login_required`, only accessible to owner

2. **Logout CSRF Vulnerability**
   - ❌ Before: Logout accessible via GET (could be CSRF bait)
   - ✅ After: Logout requires POST only (returns 405 for GET)

3. **Database Unencrypted**
   - ❌ Before: Manual SSL configuration needed
   - ✅ After: Automatic SSL mode based on host type

4. **Missing File Upload Validation**
   - ❌ Before: Any file type accepted
   - ✅ After: Whitelist (.pdf, .doc, .docx) and size limit (5 MB)

5. **No Directory Traversal Protection**
   - ❌ Before: Files served with original path
   - ✅ After: Uses `os.path.basename()` to sanitize filenames

---

## Security Best Practices Implemented

1. ✅ **Authentication Required**: All user data requires login
2. ✅ **Authorization Checks**: Users can only access their own data
3. ✅ **Input Validation**: File uploads validated
4. ✅ **Output Encoding**: Django templates auto-encode
5. ✅ **CSRF Protection**: Active on all forms
6. ✅ **HTTPS Only in Production**: Secure cookies, HSTS enabled
7. ✅ **Database Encryption**: TLS/SSL for data in transit
8. ✅ **Secure File Downloads**: Attachment-only, basename sanitization
9. ✅ **Method Filtering**: Logout only accepts POST (405 for GET)
10. ✅ **Error Handling**: Errors are generic (no information disclosure)

---

## Security Threats Mitigated

| Threat | Mitigation | Status |
|--------|-----------|--------|
| Resume File Bypass | `@login_required` + queryset isolation | ✅ Protected |
| CSRF on Logout | POST-only method requirement | ✅ Protected |
| SQL Injection | Django ORM (parameterized queries) | ✅ Protected |
| XSS | Django auto-escaping | ✅ Protected |
| Directory Traversal | `os.path.basename()` on filename | ✅ Protected |
| Unencrypted Data | Database TLS/SSL | ✅ Protected |
| Non-HTTPS Transmission | HSTS + load balancer | ✅ Protected |
| Malicious File Upload | Extension whitelist + size limit | ✅ Protected |
| Session Hijacking | Secure cookies + X-Forwarded | ✅ Protected |
| Information Disclosure | Generic error messages | ✅ Protected |