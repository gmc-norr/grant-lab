from __future__ import annotations

import logging
import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from grant_lab.auth.accounts import lock_user
from grant_lab.auth.dependencies import get_current_user
from grant_lab.auth.passwords import WeakPassword, hash_password, verify_password
from grant_lab.db.models import Profile, Subscription, User
from grant_lab.email.factory import digest_email_enabled
from grant_lab.keys.store import delete_key, key_summary, save_key
from grant_lab.web.dashboard import set_default_profile
from grant_lab.web.profile_access import readable_profile_ids

_logger = logging.getLogger(__name__)

router = APIRouter()

# Attempt-limit key prefix for POST /me/password. The LOGIN limiter is reused
# (one counter to sweep, one number to tune) but the key is the USER ID, not the
# email: a brute-force here is only reachable with a valid session cookie, so the
# account is already known, and keying on the address would let anyone who can
# guess an address lock its owner out of changing their password. The prefix
# keeps the two key spaces disjoint — login keys are addresses and always contain
# "@", so no collision is possible either way, and the prefix makes that explicit
# rather than accidental.
_PASSWORD_CHANGE_KEY_PREFIX = "me-password:"


class UserOut(BaseModel):
    id: int
    email: str
    name: str | None
    status: str
    default_profile_id: int | None


class MeOut(BaseModel):
    user: UserOut
    capabilities: dict[str, bool]


@router.get("/me", response_model=MeOut)
def get_me(user: User = Depends(get_current_user)):  # noqa: B008
    return MeOut(
        user=UserOut(
            id=user.id,
            email=user.email,
            name=user.name,
            status=user.status,
            default_profile_id=user.default_profile_id,
        ),
        capabilities={"admin": user.is_admin},
    )


class DefaultProfileIn(BaseModel):
    profile_id: int | None


class DefaultProfileOut(BaseModel):
    default_profile_id: int | None


@router.post("/me/default-profile", response_model=DefaultProfileOut)
def set_default(request: Request, body: DefaultProfileIn, user: User = Depends(get_current_user)):  # noqa: B008
    sf = request.app.state.session_factory
    with sf() as session:
        set_default_profile(session, user_id=user.id, profile_id=body.profile_id)
        session.commit()
    # set_default_profile 404s on an invalid id before we get here, so the stored
    # value now equals body.profile_id (or None when clearing).
    return DefaultProfileOut(default_profile_id=body.profile_id)


class AccountProfileOut(BaseModel):
    id: int
    name: str
    subscribed: bool


class ApiKeyOut(BaseModel):
    """What anyone may ever see of a saved key: its last four characters."""

    last4: str
    status: str
    checked_at: datetime
    updated_at: datetime


class AccountSettingsOut(BaseModel):
    name: str | None
    email: str
    is_admin: bool
    google_oidc_enabled: bool
    google_linked: bool
    has_password: bool
    profiles: list[AccountProfileOut]
    digest_email_enabled: bool = Field(
        description=(
            "True when the weekly digest will really be emailed: a transport is "
            "configured and DIGEST_DRY_RUN is off. False means subscriptions are "
            "saved but nothing is sent yet."
        )
    )
    api_key: ApiKeyOut | None = None
    api_key_storage_enabled: bool = False


@router.get("/me/settings", response_model=AccountSettingsOut)
def get_settings(request: Request, user: User = Depends(get_current_user)):  # noqa: B008
    sf = request.app.state.session_factory
    with sf() as session:
        # The picker's read-model is a SEPARATE query from GET /api/profiles —
        # Settings.tsx calls this endpoint, not that one — so it needs the read
        # rule in its own right. Without it every active profile's id AND NAME
        # goes to every user, and subscribing to one would mail them its ranked
        # calls every Monday.
        profiles = list(
            session.execute(
                select(Profile)
                .where(
                    Profile.is_active.is_(True),
                    Profile.id.in_(readable_profile_ids(user)),
                )
                .order_by(Profile.name)
            ).scalars()
        )
        subscribed_ids = set(
            session.execute(
                select(Subscription.profile_id).where(Subscription.user_id == user.id)
            ).scalars()
        )
        profile_out = [
            AccountProfileOut(id=p.id, name=p.name, subscribed=(p.id in subscribed_ids))
            for p in profiles
        ]
        key = key_summary(session, user_id=user.id)
    return AccountSettingsOut(
        name=user.name,
        email=user.email,
        is_admin=user.is_admin,
        google_oidc_enabled=request.app.state.settings.google_oidc_enabled,
        google_linked=user.oidc_sub is not None,
        has_password=user.password_hash is not None,
        profiles=profile_out,
        digest_email_enabled=digest_email_enabled(request.app.state.settings),
        api_key=None if key is None else ApiKeyOut(**vars(key)),
        api_key_storage_enabled=request.app.state.key_master is not None,
    )


class UpdateNameIn(BaseModel):
    name: str = Field(max_length=200)


class UpdateNameOut(BaseModel):
    name: str | None


@router.post("/me/name", response_model=UpdateNameOut)
def update_name(
    request: Request,
    body: UpdateNameIn,
    user: User = Depends(get_current_user),  # noqa: B008
):
    sf = request.app.state.session_factory
    with sf() as session:
        db_user = session.get(User, user.id)
        if db_user is None:
            raise HTTPException(status_code=401, detail="user not found")
        db_user.name = body.name.strip() or None
        new_name = db_user.name
        session.commit()
    return UpdateNameOut(name=new_name)


class ChangePasswordIn(BaseModel):
    # 1024-char cap mirrors LoginIn.password: argon2 cost is proportional
    # to password length; reject oversized inputs before hashing.
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


class ChangePasswordOut(BaseModel):
    ok: bool


@router.post("/me/password", response_model=ChangePasswordOut)
def change_password(
    request: Request,
    body: ChangePasswordIn,
    response: Response,
    user: User = Depends(get_current_user),  # noqa: B008
):
    sf = request.app.state.session_factory
    signer = request.app.state.session_signer
    settings = request.app.state.settings
    # ATTEMPT LIMIT, before any argon2 work (review 2026-10-26 A7). Login has had
    # one since day one; this route did not, so a stolen session cookie was a
    # brute-force oracle for the ACCOUNT password — which outlives the logout
    # that would have killed the cookie — and every guess cost one argon2 verify
    # on the request threadpool. Measured on base: 40 wrong `current_password`
    # attempts, then the right one, answered 200.
    #
    # The counter is consumed on EVERY attempt, not only failures: a successful
    # change needs one slot out of five per 15 minutes, which no human exceeds,
    # and counting only failures would let an attacker interleave a known-good
    # credential to keep the window clear.
    limiter = request.app.state.email_limiter
    if not limiter.allow(f"{_PASSWORD_CHANGE_KEY_PREFIX}{user.id}"):
        _logger.info(
            "password change rate-limited",
            extra={"event": "password_change_rate_limited", "user_id": user.id},
        )
        raise HTTPException(
            status_code=429,
            detail="too many password-change attempts; try again later",
        )
    with sf() as session:
        # Locked, and the session re-checked UNDER the lock (security review
        # 2026-10-31 S1). get_current_user ran before this request could wait on
        # anything: an admin reset or a logout may have committed since. Without
        # the recheck a revoked session still knew the old password, so it could
        # set a new one and walk away with a fresh cookie.
        db_user = lock_user(session, User.id == user.id)
        if db_user is None:
            raise HTTPException(status_code=401, detail="user not found")
        if db_user.status != "active" or db_user.session_epoch != user.session_epoch:
            raise HTTPException(status_code=401, detail="session revoked")
        # An OAuth-only account (no hash) can't mint a first password from a session.
        ok, _ = verify_password(db_user.password_hash, body.current_password)
        if db_user.password_hash is None or not ok:
            raise HTTPException(status_code=400, detail="current password is incorrect")
        try:
            db_user.password_hash = hash_password(body.new_password)
        except WeakPassword as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        db_user.session_epoch = (db_user.session_epoch or 0) + 1  # revoke other sessions
        new_epoch = db_user.session_epoch
        session.commit()
    # Re-mint THIS browser's session under the new epoch (same cookie attributes as
    # POST /auth/login).
    response.set_cookie(
        "session",
        signer.make(user_id=user.id, session_epoch=new_epoch),
        max_age=settings.session_max_age_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    return ChangePasswordOut(ok=True)


class SubscriptionsIn(BaseModel):
    profile_ids: list[int]


class SubscriptionsOut(BaseModel):
    subscribed: list[int]


@router.put("/me/subscriptions", response_model=SubscriptionsOut)
def update_subscriptions(
    request: Request,
    body: SubscriptionsIn,
    user: User = Depends(get_current_user),  # noqa: B008
):
    sf = request.app.state.session_factory
    desired = set(body.profile_ids)
    with sf() as session:
        db_user = session.get(User, user.id)
        if db_user is None:
            raise HTTPException(status_code=401, detail="user not found")
        # ONE predicate, bound once and applied to BOTH sides of the diff below.
        # Unreadable is treated exactly like inactive: invisible to the diff in
        # both directions. Filtering only `valid_ids` would be worse than not
        # filtering at all — an unreadable-but-ACTIVE profile would still enter
        # `existing_active_ids`, land in `to_remove`, and one innocent settings
        # save after a revocation would DELETE the subscription and its
        # digest_enabled preference, which re-sharing could then never restore.
        readable = readable_profile_ids(user)
        valid_ids = (
            set(
                session.execute(
                    select(Profile.id).where(
                        Profile.id.in_(desired),
                        Profile.is_active.is_(True),
                        Profile.id.in_(readable),
                    )
                ).scalars()
            )
            if desired
            else set()
        )
        # DIFF scoped to ACTIVE, READABLE-profile subscriptions only — subs to
        # temporarily-inactive or no-longer-shared profiles are left untouched so
        # their digest_enabled preference is preserved. The client can never echo
        # either kind of id back (the picker shows neither), so scoping the diff
        # this way is the only safe one.
        #
        # The consequence, chosen deliberately (plan Task 5 Step 2): a subscription
        # to a profile the user can no longer read is INVISIBLE to the picker, the
        # user cannot remove it themselves, and it RESUMES the day the owner
        # re-shares the profile — that is the price of preserving digest_enabled
        # across a revocation, and nothing is delivered while the revocation
        # stands (the digest applies the same read rule).
        existing_active_ids = set(
            session.execute(
                select(Subscription.profile_id)
                .join(Profile, Profile.id == Subscription.profile_id)
                .where(
                    Subscription.user_id == user.id,
                    Profile.is_active.is_(True),
                    Profile.id.in_(readable),
                )
            ).scalars()
        )
        # DIFF, not delete-all-then-reinsert — reinserting would reset digest_enabled.
        to_remove = existing_active_ids - valid_ids
        to_add = valid_ids - existing_active_ids
        if to_remove:
            session.execute(
                delete(Subscription).where(
                    Subscription.user_id == user.id,
                    Subscription.profile_id.in_(to_remove),
                )
            )
        for pid in to_add:
            session.add(Subscription(user_id=user.id, profile_id=pid))
        session.commit()
    return SubscriptionsOut(subscribed=sorted(valid_ids))


# Attempt-limit key prefix for PUT /me/api-key, on the same per-user limiter as
# POST /me/password (5 per 15 minutes). Each save makes one outbound call to
# Anthropic, so this also bounds how hard a session can make us call out.
_API_KEY_LIMIT_PREFIX = "me-api-key:"

# Shape only. The real test is Anthropic's answer. The cap of 300 keeps a huge
# paste from reaching the network.
_KEY_SHAPE = re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,300}")


class ApiKeyIn(BaseModel):
    # No length or pattern constraint here: the handler checks the shape and
    # answers in words, without the input. (The shared 422 handler drops the
    # input too, for the bodies that fail before the handler runs.)
    api_key: str


class ApiKeyDeleteOut(BaseModel):
    deleted: bool


@router.put("/me/api-key", response_model=ApiKeyOut)
def save_api_key(
    request: Request,
    body: ApiKeyIn,
    user: User = Depends(get_current_user),  # noqa: B008
):
    master = request.app.state.key_master
    if master is None:
        raise HTTPException(status_code=400, detail="Key storage is not set up on this server.")
    key = body.api_key.strip()
    if not _KEY_SHAPE.fullmatch(key):
        raise HTTPException(
            status_code=400,
            detail="That doesn't look like an Anthropic API key. It should start with sk-ant-.",
        )
    if not request.app.state.email_limiter.allow(f"{_API_KEY_LIMIT_PREFIX}{user.id}"):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again in 15 minutes.")
    outcome = request.app.state.key_checker(key)
    if outcome == "rejected":
        raise HTTPException(status_code=400, detail="Anthropic did not accept this key.")
    if outcome == "unavailable":
        raise HTTPException(
            status_code=400,
            detail="Couldn't reach Anthropic to check the key. Nothing was saved. Try again.",
        )
    with request.app.state.session_factory() as session:
        # Locked, and the session re-checked UNDER the lock, as in
        # change_password: the check above is a slow network call, and a logout
        # or an admin reset may have committed while it ran.
        db_user = lock_user(session, User.id == user.id)
        if db_user is None:
            raise HTTPException(status_code=401, detail="user not found")
        if db_user.status != "active" or db_user.session_epoch != user.session_epoch:
            raise HTTPException(status_code=401, detail="session revoked")
        save_key(
            session,
            user_id=user.id,
            plaintext=key,
            status=outcome,
            master=master,
            now=datetime.now(UTC),
        )
        # Read the reply inside the same transaction, so a delete or replace
        # from another tab cannot change or remove the row in between.
        summary = key_summary(session, user_id=user.id)
        session.commit()
    if summary is None:  # pragma: no cover - the row was written above, under the lock
        raise HTTPException(status_code=500, detail="key not saved")
    return ApiKeyOut(**vars(summary))


@router.delete("/me/api-key", response_model=ApiKeyDeleteOut)
def delete_api_key(request: Request, user: User = Depends(get_current_user)):  # noqa: B008
    with request.app.state.session_factory() as session:
        deleted = delete_key(session, user_id=user.id)
        session.commit()
    return ApiKeyDeleteOut(deleted=deleted)
