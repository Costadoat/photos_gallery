import logging

from django.contrib.auth import authenticate, get_user_model, login, logout, password_validation
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.conf import settings
from django.db.models import Q
from django.http import JsonResponse
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST

from .http import ApiError, api, body, client_ip, throttled, user_json

User = get_user_model()
authlog = logging.getLogger("gallery.auth")


@ensure_csrf_cookie
def me(request):
    if not request.user.is_authenticated:
        return JsonResponse({"user": None})
    people = [{"id": u.id, "name": u.first_name or u.username} for u in User.objects.filter(is_active=True).order_by("first_name")]
    return JsonResponse({"user": user_json(request.user), "people": people})


@require_POST
@api(login=False)
def login_view(request):
    b = body(request)
    username = str(b.get("username", "")).strip()
    if throttled(request, "login", 10, 900) or throttled(request, "loginu", 10, 900, username.lower()):
        raise ApiError("Trop de tentatives, réessayez dans quelques minutes.", 429)
    user = authenticate(request, username=username, password=str(b.get("password", "")))
    if not user:
        authlog.warning("LOGIN_FAILED ip=%s user=%s", client_ip(request), username)
        raise ApiError("Identifiant ou mot de passe incorrect.", 401)
    login(request, user)
    return me(request)


@require_POST
@api(login=False)
def logout_view(request):
    logout(request)
    return JsonResponse({"ok": True})


@require_POST
@api()
def change_password(request):
    b = body(request)
    if not request.user.check_password(str(b.get("old", ""))):
        raise ApiError("Mot de passe actuel incorrect.")
    try:
        password_validation.validate_password(b.get("new", ""), request.user)
    except ValidationError as e:
        raise ApiError(" ".join(e.messages))
    request.user.set_password(b["new"])
    request.user.save()
    login(request, request.user)  # garde la session ouverte
    return JsonResponse({"ok": True})


@require_POST
@api(login=False)
def reset_request(request):
    if throttled(request, "reset", 5, 3600):
        raise ApiError("Trop de demandes.", 429)
    ident = str(body(request).get("identifier", "")).strip()
    if ident:
        for u in User.objects.filter(is_active=True).filter(Q(username__iexact=ident) | Q(email__iexact=ident)):
            if u.email:
                uid, token = urlsafe_base64_encode(force_bytes(u.pk)), default_token_generator.make_token(u)
                try:
                    EmailMessage(
                        subject="Réinitialisation du mot de passe de la galerie",
                        body=(
                            f"Bonjour {u.first_name or u.username},\n\nPour choisir un nouveau mot de passe :\n"
                            f"{settings.SITE_URL}/reinit/{uid}/{token}\n\nCe lien expire au bout de quelques jours. "
                            f"Si vous n'avez rien demandé, ignorez ce message."
                        ),
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        to=[u.email],
                        reply_to=["admin@costadoat.fr"],
                    ).send()
                except Exception:  # noqa — SMTP indisponible : on ne révèle rien à l'appelant
                    authlog.exception("envoi du mail de réinitialisation impossible")
    return JsonResponse({"ok": True})  # même réponse que le compte existe ou non


@require_POST
@api(login=False)
def reset_confirm(request):
    b = body(request)
    try:
        user = User.objects.get(pk=force_str(urlsafe_base64_decode(b.get("uid", ""))))
    except (User.DoesNotExist, ValueError, TypeError, OverflowError):
        raise ApiError("Lien invalide ou expiré.")
    if not default_token_generator.check_token(user, b.get("token", "")):
        raise ApiError("Lien invalide ou expiré.")
    try:
        password_validation.validate_password(b.get("password", ""), user)
    except ValidationError as e:
        raise ApiError(" ".join(e.messages))
    user.set_password(b["password"])
    user.save()
    return JsonResponse({"ok": True})
