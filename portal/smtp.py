"""Portal SMTP. A user-scoped Windows DPAPI secret takes precedence over the environment."""
import os
import smtplib
import ssl
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.mail.backends.smtp import EmailBackend
from django.views.decorators.debug import sensitive_variables


class MailError(Exception):
    """Only fixed messages, safe for display to administrators."""


def secret_file():
    return Path(settings.BASE_DIR) / '.local' / 'smtp.dpapi'


def _crypt():
    try:
        import win32crypt
        return win32crypt
    except ImportError:
        raise MailError('Хранение пароля через интерфейс доступно на Windows с установленным pywin32.') from None


@sensitive_variables()
def store(password):
    api = _crypt()
    if not password or not password.strip():
        raise MailError('Введите новый пароль.')
    path = secret_file()
    temp = None
    try:
        encrypted = api.CryptProtectData(password.encode('utf-8'), 'PortalComp SMTP', None, None, None, 1)
        path.parent.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            output.write(encrypted)
        os.replace(temp, path)
    except Exception:
        raise MailError('Не удалось сохранить пароль. Проверьте профиль Windows и права портала на каталог .local.') from None
    finally:
        if temp:
            temp.unlink(missing_ok=True)


@sensitive_variables()
def password():
    try:
        encrypted = secret_file().read_bytes()
    except FileNotFoundError:
        return settings.EMAIL_HOST_PASSWORD
    except OSError:
        raise MailError('Нет доступа к файлу настроек почты.') from None
    try:
        return _crypt().CryptUnprotectData(encrypted, None, None, None, 1)[1].decode('utf-8')
    except Exception:
        raise MailError('Не удалось расшифровать пароль. Сохраните его заново под текущей учётной записью портала.') from None


class PortalBackend(EmailBackend):
    @sensitive_variables()
    def open(self):
        if self.connection:
            return False
        if self.host != settings.EMAIL_HOST or self.port != settings.EMAIL_PORT or not self.use_tls:
            raise MailError('Проверьте сервер, порт и STARTTLS в настройках портала.')
        self.password = password()
        if not self.password:
            raise MailError('Задайте пароль в разделе «Администрирование → Почта SMTP».')
        try:
            return super().open()
        finally:
            self.password = None


@sensitive_variables()
def check_login(entered=None):
    if getattr(settings, 'PORTAL_SQLSERVER_TRIAL', False):
        raise MailError('Проверка почты отключена в тестовом профиле MSSQL.')
    secret = entered or password()
    if not secret:
        raise MailError('Задайте пароль в разделе «Администрирование → Почта SMTP».')
    # Open only the verified TLS connection first, then isolate the AUTH step.
    backend = EmailBackend(username='', password='', use_tls=True)
    try:
        with backend:
            try:
                backend.connection.login(settings.EMAIL_HOST_USER, secret)
            except smtplib.SMTPNotSupportedError:
                raise MailError('STARTTLS работает. После шифрования сервер не предлагает SMTP AUTH. '
                                'Уточните у почтового администратора адрес и порт для входа с паролем.') from None
    except ssl.SSLCertVerificationError:
        raise MailError('Проверка сертификата не пройдена. Уточните DNS-имя сервера для PORTAL_SMTP_HOST и доверенный центр сертификации.') from None
    except smtplib.SMTPAuthenticationError:
        raise MailError('Сервер отклонил вход. Проверьте пароль и разрешение SMTP AUTH.') from None
    except smtplib.SMTPNotSupportedError:
        raise MailError('Сервер не предлагает STARTTLS на этом порту. Пароль не передавался. Уточните у почтового администратора адрес и порт с поддержкой STARTTLS.') from None
    except (OSError, UnicodeError):
        raise MailError('Не удалось подключиться к SMTP. Проверьте адрес, порт и TLS.') from None
