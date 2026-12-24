"""Account email verification and recovery."""
import hashlib
import hmac
from functools import lru_cache
import logging
import os
import re
import secrets
import string
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

import db

router = APIRouter(prefix='/api/account')
logger = logging.getLogger(__name__)
Language = Literal['zh-Hans', 'zh-Hant', 'en']
CODE_TTL = 15 * 60

MAIL = {
    'zh-Hans': ('IMR Online 验证码', '{username}，您好！\n\n您的验证码为 {code}，15 分钟内有效。',
                'IMR Online 新密码', '{username}，您好！\n\n您的新密码为 {password}。旧的登录会话已撤销。'),
    'zh-Hant': ('IMR Online 驗證碼', '{username}，您好！\n\n您的驗證碼為 {code}，15 分鐘內有效。',
                'IMR Online 新密碼', '{username}，您好！\n\n您的新密碼為 {password}。舊的登入工作階段已撤銷。'),
    'en': ('IMR Online verification code', 'Hi {username},\n\nYour verification code is {code}. It expires in 15 minutes.',
           'IMR Online new password', 'Hi {username},\n\nYour new password is {password}. Previous sessions have been revoked.'),
}


def init():
    with db._connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS account_email (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            email TEXT NOT NULL, verified INTEGER NOT NULL DEFAULT 0
        );
        CREATE UNIQUE INDEX IF NOT EXISTS verified_email
            ON account_email(email COLLATE NOCASE) WHERE verified=1;
        CREATE TABLE IF NOT EXISTS email_challenges (
            user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
            purpose TEXT, email TEXT NOT NULL, digest TEXT NOT NULL,
            issued REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(user_id,purpose)
        );
        CREATE TABLE IF NOT EXISTS email_rate (ip TEXT NOT NULL, created REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS email_rate_ip ON email_rate(ip,created);
        CREATE TABLE IF NOT EXISTS account_preferences (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            language TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS email_send_rate (email TEXT NOT NULL, created REAL NOT NULL);
        """)


def normalize_email(value):
    email = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}", email) or len(email)>254 or '..' in email:
        raise HTTPException(422, '請輸入有效的郵箱地址')
    return email.lower()


def status(user_id):
    with db._connect() as conn:
        row = conn.execute('SELECT email,verified FROM account_email WHERE user_id=?',(user_id,)).fetchone()
        language = get_language(conn,user_id)
    return {'email':row['email'] if row else '', 'verified':bool(row and row['verified']), 'language':language}


def get_language(conn,user_id):
    row = conn.execute('SELECT language FROM account_preferences WHERE user_id=?',(user_id,)).fetchone()
    return row[0] if row and row[0] in MAIL else 'en'


def enabled():
    if not (os.getenv('IMR_EMAIL_FROM') and os.getenv('IMR_EMAIL_CODE_KEY')):
        return False
    return production_access(int(time.monotonic() // 60))


@lru_cache(maxsize=1)
def production_access(_minute):
    try:
        account = ses_client().get_account()
        return bool(account.get('ProductionAccessEnabled') and account.get('SendingEnabled'))
    except Exception:
        logger.warning('SES readiness check failed')
        return False


@lru_cache(maxsize=1)
def ses_client():
    import boto3
    from botocore.config import Config
    return boto3.client('sesv2', region_name=os.getenv('AWS_REGION','us-east-2'),
                        config=Config(connect_timeout=2,read_timeout=3,retries={'total_max_attempts':1}))


def send_mail(email, subject, body):
    ses_client().send_email(
        FromEmailAddress=os.environ['IMR_EMAIL_FROM'], Destination={'ToAddresses':[email]},
        Content={'Simple':{'Subject':{'Data':subject,'Charset':'UTF-8'},
                           'Body':{'Text':{'Data':body,'Charset':'UTF-8'}}}})


def player(request):
    user = db.user_from_session(request.cookies.get('imr_session'))
    if not user:
        raise HTTPException(401, '請先登入')
    return user['id']


def check_origin(request):
    origin = request.headers.get('origin')
    if origin and origin != str(request.base_url).rstrip('/'):
        raise HTTPException(403, '無效的請求來源')


def check_request(request):
    check_origin(request)
    if not enabled():
        raise HTTPException(503, '郵件功能尚未開通')
    ip = request.client.host if request.client else 'unknown'
    with db._connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        now = time.time()
        conn.execute('DELETE FROM email_rate WHERE created < ?', (now-900,))
        if conn.execute('SELECT count(*) FROM email_rate WHERE ip=?',(ip,)).fetchone()[0]>=20:
            raise HTTPException(429, '操作過於頻繁，請稍後再試')
        conn.execute('INSERT INTO email_rate VALUES(?,?)',(ip,now))


def digest(user_id,purpose,email,code):
    message = f'{user_id}:{purpose}:{email}:{code}'.encode()
    return hmac.new(os.environ['IMR_EMAIL_CODE_KEY'].encode(),message,hashlib.sha256).hexdigest()


def issue(user_id,purpose,email,language=None):
    code = secrets.token_hex(4).upper()
    value = digest(user_id,purpose,email,code)
    with db._connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        now = time.time()
        prior = conn.execute('SELECT issued FROM email_challenges WHERE user_id=? AND purpose=?',(user_id,purpose)).fetchone()
        if prior and prior[0] > now-60:
            if purpose == 'recover':
                return
            raise HTTPException(429, '請稍候一分鐘再發送')
        conn.execute('DELETE FROM email_send_rate WHERE created<?',(now-3600,))
        recipient_count = conn.execute('SELECT count(*) FROM email_send_rate WHERE email=?',(email,)).fetchone()[0]
        total = conn.execute('SELECT count(*) FROM email_send_rate').fetchone()[0]
        if recipient_count >= 5 or total >= 100:
            if purpose == 'recover':
                return
            raise HTTPException(429, '郵件發送次數已達上限，請稍後再試')
        conn.execute('INSERT INTO email_send_rate VALUES(?,?)',(email,now))
        conn.execute('INSERT OR REPLACE INTO email_challenges VALUES(?,?,?,?,?,0)',(user_id,purpose,email,value,now))
        username = conn.execute('SELECT username FROM users WHERE id=?',(user_id,)).fetchone()[0]
        subject,template,_,_ = MAIL[language or get_language(conn,user_id)]
    try:
        send_mail(email,subject,template.format(code=code,username=username))
    except Exception:
        with db._connect() as conn:
            conn.execute("UPDATE email_challenges SET digest='' WHERE user_id=? AND purpose=? AND digest=?",(user_id,purpose,value))
        logger.error('Account email delivery failed (%s)', purpose)
        if purpose == 'verify':
            raise HTTPException(503, '郵件暫時無法發送，請稍後再試') from None


class EmailInput(BaseModel):
    email: str = Field(max_length=254)
    language: Language | None = None


class CodeInput(EmailInput):
    code: str = Field(max_length=40)


class Recovery(EmailInput):
    username: str = Field(min_length=3,max_length=24,pattern=r'^[A-Za-z0-9_\-]+$')


class RecoveryCode(Recovery, CodeInput):
    pass


@router.get('/email')
def own_status(request: Request):
    return {**status(player(request)), 'available':enabled()}


class LanguageSetting(BaseModel):
    language: Language


@router.post('/language')
def update_language(body: LanguageSetting,request: Request):
    user_id = player(request)
    check_origin(request)
    with db._connect() as conn:
        conn.execute('INSERT OR REPLACE INTO account_preferences VALUES(?,?)',(user_id,body.language))
    return {'language':body.language}


@router.post('/email/send')
def send_verification(body: EmailInput,request: Request):
    user_id=player(request)
    check_request(request)
    if status(user_id)['verified']:
        raise HTTPException(409, '目前暫不支持修改驗證郵箱.')
    issue(user_id,'verify',normalize_email(body.email),body.language)
    return {'ok':True}


def check_code(conn,user_id,purpose,email,code):
    row=conn.execute('SELECT * FROM email_challenges WHERE user_id=? AND purpose=?',(user_id,purpose)).fetchone()
    if not row or row['issued']<=time.time()-CODE_TTL or row['attempts']>=5:
        return False
    conn.execute('UPDATE email_challenges SET attempts=attempts+1 WHERE user_id=? AND purpose=?',(user_id,purpose))
    code=code.strip().upper()
    return bool(re.fullmatch('[0-9A-F]{8}',code) and hmac.compare_digest(row['digest'],digest(user_id,purpose,email,code)))


@router.post('/email/verify')
def verify(body: CodeInput,request: Request):
    user_id=player(request)
    check_request(request)
    email=normalize_email(body.email)
    with db._connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        prior=conn.execute('SELECT verified FROM account_email WHERE user_id=?',(user_id,)).fetchone()
        if prior and prior[0]:
            raise HTTPException(409, '目前暫不支持修改驗證郵箱.')
        accepted=check_code(conn,user_id,'verify',email,body.code)
        if accepted:
            if conn.execute('SELECT 1 FROM account_email WHERE email=? COLLATE NOCASE AND verified=1',(email,)).fetchone():
                raise HTTPException(409, '此郵箱已被驗證')
            conn.execute('INSERT OR REPLACE INTO account_email VALUES(?,?,1)',(user_id,email))
            conn.execute('DELETE FROM email_challenges WHERE user_id=? AND purpose=?',(user_id,'verify'))
    if not accepted:
        raise HTTPException(400, '驗證碼無效、過期或嘗試次數已用完')
    return {'ok':True}


def recovery_user(body,email):
    with db._connect() as conn:
        row=conn.execute('SELECT u.id FROM users u JOIN account_email e ON e.user_id=u.id WHERE u.username=? AND e.email=? COLLATE NOCASE AND e.verified=1',(body.username,email)).fetchone()
    return row[0] if row else None


@router.post('/recovery/send')
def send_recovery(body: Recovery,request: Request):
    check_request(request)
    email=normalize_email(body.email)
    user_id=recovery_user(body,email)
    if user_id is not None:
        issue(user_id,'recover',email,body.language)
    return {'ok':True}


def new_password():
    chars=[secrets.choice(group) for group in ('!@#$%^&*_-+=',string.ascii_uppercase,string.ascii_lowercase,string.digits) for _ in range(2)]
    secrets.SystemRandom().shuffle(chars)
    return ''.join(chars)


def reset(body,request):
    check_request(request)
    email=normalize_email(body.email)
    user_id=recovery_user(body,email)
    if user_id is None:
        raise HTTPException(400, '驗證碼無效、過期或嘗試次數已用完')
    with db._connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        accepted=check_code(conn,user_id,'recover',email,body.code)
        if accepted:
            password=new_password()
            conn.execute('UPDATE users SET password_hash=? WHERE id=?',(db._password_hash(password),user_id))
            conn.execute('DELETE FROM sessions WHERE user_id=?',(user_id,))
            conn.execute('DELETE FROM email_challenges WHERE user_id=? AND purpose=?',(user_id,'recover'))
            try:
                _,_,subject,template = MAIL[body.language or get_language(conn,user_id)]
                send_mail(email,subject,template.format(password=password,username=body.username))
            except Exception:
                logger.error('Password recovery delivery failed')
                raise HTTPException(503, '郵件暫時無法發送，密碼未變更') from None
    if not accepted:
        raise HTTPException(400, '驗證碼無效、過期或嘗試次數已用完')
    return user_id
