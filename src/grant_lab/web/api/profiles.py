from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from grant_lab.auth.dependencies import get_current_user
from grant_lab.db.models import (
    Profile,
    ProfileBootstrapJob,
    ProfileHandoverOffer,
    ProfileKind,
    ProfileLevel,
    ProfileViewer,
    Subscription,
    User,
)
from grant_lab.embeddings.similarity import build_profile_text
from grant_lab.profiles import post_edit
from grant_lab.profiles.create import create_profile_by_hand, create_profile_with_bootstrap
from grant_lab.profiles.fields import FieldValidationError, parse_structured
from grant_lab.profiles.fingerprint import rank_fingerprint
from grant_lab.profiles.forms import (
    ALLOWED_CURRENCIES,
    BUDGET_MAX,
    BUDGET_MIN,
    TRL_MAX,
    TRL_MIN,
    bounded_int_or_400,
    parse_members_strict,
    split_lines,
)
from grant_lab.profiles.funders import UnknownFunderError, list_funders, set_funder_included
from grant_lab.ranking.freshness import FreshnessContext
from grant_lab.web.profile_access import can_read_profile, readable_profile_ids

router = APIRouter()
_logger = logging.getLogger(__name__)


class ProfileListItemOut(BaseModel):
    id: int
    name: str
    kind: str
    level: str | None
    areas_count: int
    budget_currency: str | None
    description: str
    is_owner: bool = Field(description="The viewer created this profile.")
    can_edit: bool = Field(
        description=(
            "The viewer may edit it: its owner or an admin, the same rule as GET /profiles/{id}."
        )
    )


class ProfileOfferOut(BaseModel):
    """What the sender (the owner, or an admin) sees of a handover offer: to
    whom, when, and one of four words. Never WHY a recipient has not accepted:
    a name clash is told only to the recipient (per-user keys spec, Part 3,
    step 5). A Literal, so the generated TS type is the union."""

    # So Withdraw can name the offer the card SHOWS. Without it, a stale tab
    # took back whatever offer was open now (outside review 2026-12-07).
    id: int
    status: Literal["open", "accepted", "declined", "withdrawn"]
    to_email: str
    created_at: datetime


class IncomingOfferOut(BaseModel):
    """An open handover offer addressed to the caller, for their Profiles page.

    The recipient usually cannot READ the profile yet (it is private until they
    accept). Its name and who sent it are the point of the offer, and are all
    this shows."""

    id: int
    profile_id: int
    profile_name: str
    from_name: str
    created_at: datetime


class ProfilesListOut(BaseModel):
    profiles: list[ProfileListItemOut]
    incoming_offers: list[IncomingOfferOut]


def _flatten_structured(p: Profile) -> dict:
    """Mirror of parse_structured: unwrap structured.{org,eligibility,funding,geo}
    into flat form fields. Read via .get — org exists only for org units,
    career_stage only for individuals. NOTE the one asymmetry: flat
    `funding_instruments` is stored as structured["funding"]["instruments"]."""
    s = p.structured or {}
    elig = s.get("eligibility") or {}
    org = s.get("org") or {}
    funding = s.get("funding") or {}
    geo = s.get("geo") or {}
    return {
        "areas": list(s.get("areas") or []),
        "budget_min": s.get("budget_min"),
        "budget_max": s.get("budget_max"),
        "trl_min": s.get("trl_min"),
        "trl_max": s.get("trl_max"),
        "must_include": list(s.get("must_include") or []),
        "hard_exclusions": list(s.get("hard_exclusions") or []),
        "org_type": org.get("org_type"),
        "capabilities": list(org.get("capabilities") or []),
        "patient_populations": list(org.get("patient_populations") or []),
        "scale": org.get("scale"),
        "career_stage": elig.get("career_stage"),
        "role": elig.get("role"),
        "years_since_phd": elig.get("years_since_phd"),
        "applicant_types": list(elig.get("applicant_types") or []),
        "funding_instruments": list(funding.get("instruments") or []),
        "funder_exclusions": list(funding.get("funder_exclusions") or []),
        "country": geo.get("country"),
        "host_institution": geo.get("host_institution"),
    }


class ProfileDetailOut(BaseModel):
    id: int
    name: str
    kind: str
    level: str | None
    description: str
    budget_currency: str | None
    # rubric
    areas: list[str]
    budget_min: int | None
    budget_max: int | None
    trl_min: int | None
    trl_max: int | None
    must_include: list[str]
    hard_exclusions: list[str]
    # namespaced -> flat
    org_type: str | None
    capabilities: list[str]
    patient_populations: list[str]
    scale: str | None
    career_stage: str | None
    role: str | None
    years_since_phd: int | None
    applicant_types: list[str]
    funding_instruments: list[str]
    funder_exclusions: list[str]
    country: str | None
    host_institution: str | None
    # state
    can_edit: bool
    # Whether TRANSFERRING this profile away from its current owner would cost
    # them their own read access, per transfer_read_effect (Task 1). D17: the
    # transfer UI must be able to say this BEFORE the act, so it lives here,
    # not only on the accept response. False for every reader who is not
    # the owner -- transfer_read_effect returns False in that case, since the
    # transfer takes nothing from someone who is not being transferred FROM.
    outgoing_lost_read: bool
    # The owner's UI has to render its own current state; the only alternative
    # would be guessing, or a second endpoint that does not exist. A Literal, not
    # a bare `str`, so the generated TS type is the union and a frontend that
    # compares against a third spelling fails to compile instead of silently
    # rendering the wrong branch.
    visibility: Literal["private", "org"]
    bootstrap_status: str | None
    bootstrap_pubmed_status: str | None
    publications_fetched: int | None
    # The newest handover offer, if the CURRENT owner sent it (see
    # _latest_offer_for_owner). None for anyone who cannot edit the profile.
    offer: ProfileOfferOut | None


def _profile_for_edit(session, *, profile_id: int, user: User) -> Profile:
    """The profile `user` may EDIT, or the right refusal — in this exact order.

    THREE checks, never two. Collapsing the last two into a single
    `if not can_edit: raise 403` is the mutation two reviewers named: the owner
    gate still holds, and every id in the database becomes answerable — 403 for
    one that exists, 404 for one that does not.

    Reading stays WIDER than editing. A colleague the profile is shared with
    reaches the 403; only someone who cannot read it at all sees the 404.
    """
    # FOR UPDATE, not a bare get. Without the lock two writers can both read
    # owner A, both pass the authorization check below, and the second then
    # computes its effects for an owner that no longer holds the profile.
    #
    # The lock lives here rather than in any one handler on purpose: locking
    # one caller would leave the others racing it. (The recipient's accept and
    # decline do not come through here; _open_offer_for_recipient takes the
    # same row lock for them.) The cost is that TEN call sites inherit it,
    # reaching TWENTY routes -- and SEVEN of those are reads, which now take an
    # exclusive row lock they do not need (counted 2026-12-07; a count in a
    # comment rots, so recount with `grep -n "_profile_for_edit(session"` and
    # `grep -n "_board_for_edit(" web/api/boards.py` before trusting it):
    #
    # Named, not numbered: line citations here were invalidated twice by other
    # commits on this same branch. A name survives an edit above it.
    #
    #   GET  /profiles/{id}/viewers     list_profile_viewers        <- READ
    #   PUT  /profiles/{id}/viewers     replace_profile_viewers
    #   POST /profiles/{id}/viewers     add_profile_viewer
    #   PUT  /profiles/{id}/visibility  set_profile_visibility
    #   GET  /profiles/{id}/funders         list_profile_funders    <- READ
    #   PUT  /profiles/{id}/funders/{slug}  set_profile_funder
    #   POST   /profiles/{id}/offer     offer_profile
    #   DELETE /profiles/{id}/offer     withdraw_profile_offer
    #   POST /boards                    boards.py::create_board
    #   (via boards.py::_board_for_edit) 11 board routes, of which
    #        GET /boards/{id}, GET .../preview, GET .../queue,
    #        GET .../items and GET .../auto-preview are READS
    #
    # That is deliberate, not an oversight: a board's edit permission IS its
    # profile's edit permission, so the read paths share the gate and cannot
    # be split from it without splitting the gate. Each route releases the lock
    # at the end of its `with sf() as session:` block.
    #
    # ONE of those routes holds it for a long time, and it is not free:
    # approve_items reaches here through _board_for_edit and then runs the QR
    # encode loop inside its own session, so this profile row is locked for that
    # whole batch -- bounded at ~8.7 s for one approve, and longer under
    # concurrency because qr.py's `_encode_lock` is process-wide. The reversal
    # is named and measured at that call site in web/api/boards.py; do not read
    # this helper as "nothing slow runs under the lock". It did once.
    #
    # NOT every profile mutation passes here. `update_profile` inlines this
    # same three-check ladder rather than calling this helper -- pinned that way
    # by tests/architecture/test_profile_access_single_source.py -- and since
    # 2026-10-31 takes the same FOR UPDATE itself (beta review F6: an edit used
    # to commit after a transfer had removed its author's access). Pinned by
    # test_an_edit_in_flight_holds_the_row_so_an_accept_waits_for_it.
    #
    # If profile-scoped read latency ever matters, the fix is a separate
    # lock-free read gate, not removing this.
    p = session.execute(
        select(Profile).where(Profile.id == profile_id).with_for_update()
    ).scalar_one_or_none()
    if p is None or p.is_active is False:
        raise HTTPException(status_code=404, detail="profile not found")
    if not can_read_profile(session, user, p.id):
        raise HTTPException(status_code=404, detail="profile not found")
    if p.created_by != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="not authorized")
    return p


def transfer_read_effect(session, *, profile: Profile, outgoing: User) -> bool:
    """True when `outgoing` will LOSE read access if `profile` leaves them.

    Computed, never asserted. `readable_profile_ids` short-circuits on
    `if user.is_admin` (profile_access.py:61) and returns every profile, so an
    admin previous owner loses nothing; `visibility='org'` and an explicit
    ProfileViewer row each keep access too. The decisions note records that an
    earlier revision stated the revocation unconditionally and was wrong, so the
    transfer UI must render THIS, not a fixed sentence.

    Asks the single-source predicate as if the transfer had already happened, by
    excluding only the owner arm -- which is the one arm the transfer removes.
    """
    if profile.created_by != outgoing.id:
        return False  # not the owner; the transfer takes nothing from them
    return not _readable_ignoring_ownership(session, outgoing, profile.id)


def _readable_ignoring_ownership(session, user: User, profile_id: int) -> bool:
    """`can_read_profile` with the owner arm neutralised -- and, as a side
    effect of HOW that is done, the profile_viewers arm too.

    `readable_profile_ids` has an admin arm, an owner arm, a `visibility ==
    'org'` arm and a profile_viewers arm (profile_access.py:61-73). Probing
    `can_read_profile` with a synthetic `id=-1` user correctly drops the owner
    arm -- `created_by == -1` can never match a real row -- but the SAME probe
    also drops the profile_viewers arm, because that arm is keyed on the same
    `user.id` (`ProfileViewer.user_id == -1` can never match either). The
    probe cannot neutralise one without the other; both happen to be indexed
    by identity.

    That is why the viewer row is re-asked for below, for the REAL user id:
    it puts back the one arm the probe took out along with ownership. This is
    a lookup of one row, not a second copy of the read rule -- it asks the
    exact question `readable_profile_ids` itself asks for this user
    (`ProfileViewer` matching this `profile_id` and this `user.id`), with no
    `or_`, no visibility comparison and no admin branch of its own, so there
    is nothing here for a rule to drift out of sync with.

    Implemented by asking the real predicate about a user whose id cannot match
    `created_by` -- rather than by rewriting the arms here, which
    tests/architecture/test_profile_access_single_source.py forbids and which is
    how a second read rule gets born.
    """
    probe = SimpleNamespace(id=-1, is_admin=user.is_admin)
    if can_read_profile(session, probe, profile_id):
        return True
    viewer = session.scalar(
        select(ProfileViewer.user_id).where(
            ProfileViewer.profile_id == profile_id,
            ProfileViewer.user_id == user.id,
        )
    )
    return viewer is not None


def _latest_offer_for_owner(session, p: Profile) -> ProfileOfferOut | None:
    """The newest handover offer on `p`, if its current owner sent it.

    "Newest" is by id. An accepted offer moved ownership to its recipient, so
    its sender is no longer the owner and it never shows here: the new owner
    sees a clean card. A declined or withdrawn offer from the current owner
    stays visible until they send the next one.
    """
    row = session.execute(
        select(ProfileHandoverOffer, User.email)
        .join(User, User.id == ProfileHandoverOffer.to_user_id)
        .where(ProfileHandoverOffer.profile_id == p.id)
        .order_by(ProfileHandoverOffer.id.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    offer, to_email = row
    if offer.from_user_id != p.created_by:
        return None
    return ProfileOfferOut.model_validate(
        {
            "id": offer.id,
            "status": offer.status,
            "to_email": to_email,
            "created_at": offer.created_at,
        }
    )


@router.get("/profiles", response_model=ProfilesListOut)
def list_profiles(request: Request, user: User = Depends(get_current_user)):  # noqa: B008
    sf = request.app.state.session_factory
    with sf() as session:
        rows = list(
            session.execute(
                select(Profile)
                .where(
                    Profile.is_active.is_(True),
                    Profile.id.in_(readable_profile_ids(user)),
                )
                .order_by(Profile.name)
            ).scalars()
        )
        out = [
            ProfileListItemOut(
                id=p.id,
                name=p.name,
                kind=p.kind,
                level=p.level,
                areas_count=len((p.structured or {}).get("areas") or []),
                budget_currency=p.budget_currency,
                description=p.description or "",
                is_owner=p.created_by == user.id,
                can_edit=p.created_by == user.id or user.is_admin,
            )
            for p in rows
        ]
        incoming = [
            IncomingOfferOut(
                id=offer.id,
                profile_id=offer.profile_id,
                profile_name=profile_name,
                from_name=from_name or from_email,
                created_at=offer.created_at,
            )
            for offer, profile_name, from_name, from_email in session.execute(
                select(ProfileHandoverOffer, Profile.name, User.name, User.email)
                .join(Profile, Profile.id == ProfileHandoverOffer.profile_id)
                .join(User, User.id == ProfileHandoverOffer.from_user_id)
                .where(
                    ProfileHandoverOffer.to_user_id == user.id,
                    ProfileHandoverOffer.status == "open",
                    Profile.is_active.is_(True),
                )
                .order_by(ProfileHandoverOffer.id)
            ).all()
        ]
    return ProfilesListOut(profiles=out, incoming_offers=incoming)


@router.get("/profiles/{profile_id}", response_model=ProfileDetailOut)
def get_profile(
    request: Request,
    profile_id: int,
    user: User = Depends(get_current_user),  # noqa: B008
):
    sf = request.app.state.session_factory
    with sf() as session:
        p = session.get(Profile, profile_id)
        if p is None or p.is_active is False:
            raise HTTPException(status_code=404, detail="profile not found")
        # 404, not 403. A 403 confirms the profile exists, and profile NAMES are the
        # thing worth not confirming: someone can walk /api/profiles/1..N and
        # ENUMERATE who is working on what. Identical detail string to the line
        # above, so the two answers are the same answer.
        if not can_read_profile(session, user, p.id):
            raise HTTPException(status_code=404, detail="profile not found")
        can_edit = p.created_by == user.id or user.is_admin
        outgoing_lost_read = transfer_read_effect(session, profile=p, outgoing=user)
        job = session.execute(
            select(ProfileBootstrapJob).where(ProfileBootstrapJob.profile_id == profile_id)
        ).scalar_one_or_none()
        flat = _flatten_structured(p)
        core = {
            "id": p.id,
            "name": p.name,
            "kind": p.kind,
            "level": p.level,
            "description": p.description or "",
            "budget_currency": p.budget_currency,
            "visibility": p.visibility,
        }
        # Defense-in-depth: only the owner/admin (who polls on the edit page) sees job state.
        if can_edit and job is not None:
            boot = {
                "bootstrap_status": job.status,
                "bootstrap_pubmed_status": job.pubmed_status,
                "publications_fetched": job.publications_fetched,
            }
        else:
            boot = {
                "bootstrap_status": None,
                "bootstrap_pubmed_status": None,
                "publications_fetched": None,
            }
        offer = _latest_offer_for_owner(session, p) if can_edit else None
    return ProfileDetailOut(
        **core,
        **flat,
        can_edit=can_edit,
        outgoing_lost_read=outgoing_lost_read,
        offer=offer,
        **boot,
    )


class StructuredFieldsIn(BaseModel):
    """The 13 structured-profile fields a create and an update both accept.

    Each is raw text exactly as the form sends it; `parse_structured` is the one
    place that validates and normalises them. Declared once so the two request
    bodies cannot drift apart.
    """

    areas: str = ""
    career_stage: str = ""
    applicant_types: str = ""
    role: str = ""
    years_since_phd: str = ""
    org_type: str = ""
    capabilities: str = ""
    patient_populations: str = ""
    scale: str = ""
    funding_instruments: str = ""
    funder_exclusions: str = ""
    country: str = ""
    host_institution: str = ""

    def structured_raw(self) -> dict[str, str]:
        """The `raw` mapping `parse_structured` takes, built from the 13 fields."""
        return {name: getattr(self, name) for name in StructuredFieldsIn.model_fields}


class ProfileCreateIn(StructuredFieldsIn):
    name: str
    kind: str = "organizational_unit"
    level: str = ""
    orcids: str = ""
    names_affiliations: str = ""
    pasted_grants: str = ""
    mission_text: str = ""
    # "draft": a bootstrap job drafts the description from publications and
    # text, and the edit form is locked until it finishes. "by_hand": no job;
    # `mission_text` becomes the description and the form is open at once.
    fill: Literal["draft", "by_hand"] = "draft"


class ProfileCreateOut(BaseModel):
    id: int


@router.post("/profiles", response_model=ProfileCreateOut)
def create_profile(
    request: Request,
    body: ProfileCreateIn,
    background: BackgroundTasks,
    user: User = Depends(get_current_user),  # noqa: B008
):
    # Trimmed and bounded exactly as a rename is (update_profile), so "Lab "
    # and "Lab" cannot both exist and the Edit page's always-sent name never
    # turns a plain save into a rename.
    name = body.name.strip()
    if not 1 <= len(name) <= 200:
        raise HTTPException(status_code=400, detail="name must be 1 to 200 characters")
    if len(body.pasted_grants) > 100_000:
        raise HTTPException(status_code=413, detail="pasted grants too large (max 100 KB)")
    if len(body.mission_text) > 10_240:
        raise HTTPException(status_code=413, detail="mission text too large (max 10 KB)")
    if body.fill == "by_hand" and (
        body.orcids.strip() or body.names_affiliations.strip() or body.pasted_grants.strip()
    ):
        raise HTTPException(
            status_code=400, detail="publications and past grants are only used when drafting"
        )
    valid_kinds = {k.value for k in ProfileKind}
    kind = body.kind if body.kind in valid_kinds else ProfileKind.ORGANIZATIONAL_UNIT.value
    level_val: str | None = None
    if kind == ProfileKind.ORGANIZATIONAL_UNIT.value:
        level_val = body.level.strip() or None
        if level_val is not None and level_val not in {x.value for x in ProfileLevel}:
            raise HTTPException(status_code=400, detail=f"unknown level: {body.level!r}")
    try:
        user_structured = parse_structured(kind=kind, raw=body.structured_raw())
    except FieldValidationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e

    sf = request.app.state.session_factory
    with sf() as session:
        existing = session.execute(
            select(Profile.id).where(
                Profile.name == name,
                Profile.is_active.is_(True),
                # Scoped to the caller, matching uq_profiles_active_owner_name.
                # The pre-check and the index must agree: a mismatch is how
                # this defect happened -- the handler and the schema each
                # enforced something, and neither enforced what :284 says.
                Profile.created_by == user.id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail="profile name already exists")
    members = parse_members_strict(body.orcids, body.names_affiliations)
    seed_payload = {
        "name": name,
        "kind": kind,
        "level": level_val,
        "members": [
            {"orcid": m.orcid, "name": m.name, "affiliation": m.affiliation} for m in members
        ],
        "pasted_grants": body.pasted_grants,
        "mission_text": body.mission_text,
    }
    try:
        with sf() as session:
            if body.fill == "by_hand":
                profile = create_profile_by_hand(
                    session=session,
                    owner_id=user.id,
                    name=name,
                    kind=kind,
                    level=level_val,
                    structured={**user_structured},
                    description=body.mission_text.strip(),
                )
            else:
                profile = create_profile_with_bootstrap(
                    session=session,
                    owner_id=user.id,
                    name=name,
                    kind=kind,
                    level=level_val,
                    structured={**user_structured},
                    seed_payload=seed_payload,
                )
            session.commit()
            session.refresh(profile)
            new_id = profile.id
            has_description = bool((profile.description or "").strip())
    except IntegrityError as e:
        raise HTTPException(status_code=409, detail="profile name already exists") from e
    # A drafted profile starts matching when its bootstrap job finishes
    # (profiles/bootstrap_worker.py). A by-hand profile with a description
    # starts now; one without starts on its first save in the edit form.
    if body.fill == "by_hand" and has_description:
        background.add_task(
            post_edit.refresh_and_backfill_in_background,
            session_factory=sf,
            embed_client=request.app.state.embed_client,
            profile_id=new_id,
            refresh_embedding=True,
        )
    return ProfileCreateOut(id=new_id)


class ProfileUpdateIn(StructuredFieldsIn):
    # Optional, so every existing caller keeps its meaning: None (or the key
    # left out) keeps the name. Added so a recipient told "Rename yours, then
    # accept" has a way to rename (outside review 2026-12-07).
    name: str | None = None
    description: str = ""
    budget_min: str = ""
    budget_max: str = ""
    budget_currency: str = ""
    trl_min: str = ""
    trl_max: str = ""
    must_include: str = ""
    hard_exclusions: str = ""
    level: str = ""


class ProfileUpdateOut(BaseModel):
    id: int


@router.put("/profiles/{profile_id}", response_model=ProfileUpdateOut)
def update_profile(
    request: Request,
    profile_id: int,
    body: ProfileUpdateIn,
    background: BackgroundTasks,
    user: User = Depends(get_current_user),  # noqa: B008
):
    if len(body.description) > 50_000:
        raise HTTPException(status_code=413, detail="description too long (max 50 KB)")
    parsed_budget_min = bounded_int_or_400(
        body.budget_min, field="budget_min", low=BUDGET_MIN, high=BUDGET_MAX
    )
    parsed_budget_max = bounded_int_or_400(
        body.budget_max, field="budget_max", low=BUDGET_MIN, high=BUDGET_MAX
    )
    parsed_trl_min = bounded_int_or_400(body.trl_min, field="trl_min", low=TRL_MIN, high=TRL_MAX)
    parsed_trl_max = bounded_int_or_400(body.trl_max, field="trl_max", low=TRL_MIN, high=TRL_MAX)
    normalized_currency = (body.budget_currency or "").strip().upper()
    if normalized_currency not in ALLOWED_CURRENCIES:
        raise HTTPException(status_code=400, detail=f"unknown currency: {body.budget_currency!r}")
    new_name = None if body.name is None else body.name.strip()
    if new_name is not None and not 1 <= len(new_name) <= 200:
        raise HTTPException(status_code=400, detail="name must be 1 to 200 characters")

    sf = request.app.state.session_factory
    embed_text_changed = False
    with sf() as session:
        # FOR UPDATE, for the reason _profile_for_edit gives: authorize and write
        # under the same row lock an accept takes, so the two commit in one
        # order. An unlocked read let an edit authorized as owner commit AFTER a
        # transfer had removed that owner's access (beta review 2026-10-31 F6).
        # Held to the commit below; the embedding/backfill runs after it.
        p = session.execute(
            select(Profile).where(Profile.id == profile_id).with_for_update()
        ).scalar_one_or_none()
        if p is None or p.is_active is False:
            raise HTTPException(status_code=404, detail="profile not found")
        # 404, not 403 — the same ladder _profile_for_edit runs, inlined here
        # because the architecture gate requires this pinned surface to CALL the
        # single-source predicate itself. Authorization is UNCHANGED (the line
        # below is still created_by-or-admin); what changes is the ORACLE. This
        # route used to 404 only for a missing or inactive id and 403 for every
        # active profile the caller did not own, so a stranger learned a private
        # profile exists by trying to edit it and could ENUMERATE names by
        # walking /api/profiles/1..N. Never widen the created_by line below to
        # the read rule: reading is wider than editing, and a colleague the
        # profile is shared with must reach the 403.
        if not can_read_profile(session, user, p.id):
            raise HTTPException(status_code=404, detail="profile not found")
        if p.created_by != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="not authorized")
        active_job = session.execute(
            select(ProfileBootstrapJob.id).where(
                ProfileBootstrapJob.profile_id == profile_id,
                ProfileBootstrapJob.status.in_(("queued", "running")),
            )
        ).scalar_one_or_none()
        if active_job is not None:
            raise HTTPException(
                status_code=409, detail="profile is still drafting — try again shortly"
            )
        old_embed_text = build_profile_text(p)
        old_rank_fp = rank_fingerprint(p)
        p.description = body.description
        # Write the name only when it really changes. The Edit page always sends
        # `name`, and create stores names as typed, so a stored "Solo " comes
        # back as "Solo ": assigning the stripped form would rename it, change
        # rank_fingerprint (the name is hashed) and could clash with "Solo".
        if new_name is not None and new_name != p.name.strip():
            p.name = new_name
        if p.kind == ProfileKind.ORGANIZATIONAL_UNIT.value:
            lv = (body.level or "").strip() or None
            if lv is not None and lv not in {x.value for x in ProfileLevel}:
                raise HTTPException(status_code=400, detail=f"unknown level: {body.level!r}")
            p.level = lv
        base = {
            "areas": split_lines(body.areas),
            "budget_min": parsed_budget_min,
            "budget_max": parsed_budget_max,
            "trl_min": parsed_trl_min,
            "trl_max": parsed_trl_max,
            "must_include": split_lines(body.must_include),
            "hard_exclusions": split_lines(body.hard_exclusions),
        }
        try:
            new_ns = parse_structured(kind=p.kind, raw=body.structured_raw())
        except FieldValidationError as e:
            raise HTTPException(status_code=e.status_code, detail=e.message) from e
        new_ns.pop("areas", None)  # base owns areas
        p.structured = {**base, **new_ns}
        p.budget_currency = normalized_currency or None
        new_embed_text = build_profile_text(p)
        embed_text_changed = old_embed_text.strip() != new_embed_text.strip()
        new_rank_fp = rank_fingerprint(p)
        rank_inputs_changed = old_rank_fp != new_rank_fp
        try:
            session.commit()
        except IntegrityError as e:
            # uq_profiles_active_owner_name: the OWNER already has another
            # active profile with this name. The same words as create's 409.
            raise HTTPException(status_code=409, detail="profile name already exists") from e

    # Schedule on the RANK fingerprint, not on `body.description`. The embed
    # inputs are a subset of the rank inputs, so this schedules a superset of
    # the EMBED scheduling: `refresh_embedding` can never fire without
    # `rank_inputs_changed`.
    #
    # It is NOT a superset of the old `body.description` guard, and deliberately
    # so: an identical PUT with a non-empty description used to schedule 90 days
    # of backfill and now schedules nothing (test_an_identical_put_schedules_nothing).
    # What it gains is the other direction -- an edit that changes only
    # `structured`, or that blanks the description, used to schedule nothing at
    # all and left the vector describing content the profile no longer has.
    #
    # This comparison is in-memory (`new`) against DB-loaded (`old`):
    # expire_on_commit=False (db/session.py:58) means committing does NOT
    # reload the row, so moving these lines cannot make the representations
    # match. It is safe only because the canonicalizer in
    # profiles/fingerprint.py normalizes numbers and omits empties.
    if rank_inputs_changed:
        background.add_task(
            post_edit.refresh_and_backfill_in_background,
            session_factory=sf,
            embed_client=request.app.state.embed_client,
            profile_id=profile_id,
            refresh_embedding=embed_text_changed,
        )
    return ProfileUpdateOut(id=profile_id)


# --------------------------------------------------------------------------
# Sharing. Four operations over two paths, all gated by _profile_for_edit:
# 404 for a profile the caller cannot READ, 403 for one they can read but not
# EDIT. A viewer who could re-share is not a viewer, and the owner is not the
# owner.
#
# These four are the ONLY functions outside db/models.py and web/profile_access.py
# allowed to touch ProfileViewer or the visibility column, and they are exempt in
# tests/architecture/test_profile_access_single_source.py BY NAME: they manage
# the rows, they do not decide access. Renaming one loses its exemption.
# --------------------------------------------------------------------------


class ProfileViewerOut(BaseModel):
    user_id: int
    # Name and email, not bare ids: `[3, 17]` is unusable in a UI, and the owner
    # has no other endpoint that could turn an id into a person (/api/admin/users
    # is admin-only).
    name: str | None
    email: str


class ProfileViewersOut(BaseModel):
    viewers: list[ProfileViewerOut]


def _viewers_out(rows) -> ProfileViewersOut:
    """Rows of (id, name, email) -> the response. Holds no query of its own: the
    SELECT over ProfileViewer must stay inside a by-name exempt function."""
    return ProfileViewersOut(
        viewers=[ProfileViewerOut(user_id=r.id, name=r.name, email=r.email) for r in rows]
    )


@router.get("/profiles/{profile_id}/viewers", response_model=ProfileViewersOut)
def list_profile_viewers(
    request: Request,
    profile_id: int,
    user: User = Depends(get_current_user),  # noqa: B008
):
    sf = request.app.state.session_factory
    with sf() as session:
        p = _profile_for_edit(session, profile_id=profile_id, user=user)
        rows = session.execute(
            select(User.id, User.name, User.email)
            .join(ProfileViewer, ProfileViewer.user_id == User.id)
            .where(ProfileViewer.profile_id == p.id)
            .order_by(User.email)
        ).all()
    return _viewers_out(rows)


class ProfileViewersIn(BaseModel):
    user_ids: list[int]


@router.put("/profiles/{profile_id}/viewers", response_model=ProfileViewersOut)
def replace_profile_viewers(
    request: Request,
    profile_id: int,
    body: ProfileViewersIn,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """Reconcile the viewer list to `user_ids`, and answer with the server's truth.

    Ids that are not active users are dropped SILENTLY rather than 400'd — the
    same shape update_subscriptions uses, and for the same reason: a per-id error
    would be a user-existence oracle, and the client can reconcile from the
    response. The owner's own id is ignored; created_by already grants access and
    a row would let "remove this viewer" lock an owner out of their own profile.

    A DIFF, not delete-all-then-reinsert: added_at is a real timestamp and
    re-inserting an unchanged viewer would reset it.
    """
    sf = request.app.state.session_factory
    with sf() as session:
        p = _profile_for_edit(session, profile_id=profile_id, user=user)
        desired = set(body.user_ids) - {p.created_by}
        valid_ids = (
            set(
                session.execute(
                    select(User.id).where(User.id.in_(desired), User.status == "active")
                ).scalars()
            )
            if desired
            else set()
        )
        existing = set(
            session.execute(
                select(ProfileViewer.user_id).where(ProfileViewer.profile_id == p.id)
            ).scalars()
        )
        to_remove = existing - valid_ids
        if to_remove:
            session.execute(
                delete(ProfileViewer).where(
                    ProfileViewer.profile_id == p.id,
                    ProfileViewer.user_id.in_(to_remove),
                )
            )
        for uid in sorted(valid_ids - existing):
            session.add(ProfileViewer(profile_id=p.id, user_id=uid))
        # Emptying the list does NOT touch visibility. A private profile with no
        # viewers is exactly that; flipping it back to 'org' here would re-share
        # it with the whole organization as a side effect of un-sharing it.
        session.commit()
        rows = session.execute(
            select(User.id, User.name, User.email)
            .join(ProfileViewer, ProfileViewer.user_id == User.id)
            .where(ProfileViewer.profile_id == profile_id)
            .order_by(User.email)
        ).all()
    return _viewers_out(rows)


class AddProfileViewerIn(BaseModel):
    email: str


@router.post("/profiles/{profile_id}/viewers", response_model=ProfileViewersOut)
def add_profile_viewer(
    request: Request,
    profile_id: int,
    body: AddProfileViewerIn,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """Add one viewer BY EMAIL.

    PUT {user_ids} cannot be the only way in: a non-admin owner has no endpoint
    that lists users, so they could never learn a colleague's id.

    Unknown, non-active or otherwise unaddable address -> one GENERIC 400, the
    same answer every time, so this endpoint is not a directory of who has an
    account.
    """
    sf = request.app.state.session_factory
    with sf() as session:
        p = _profile_for_edit(session, profile_id=profile_id, user=user)
        email = (body.email or "").strip().lower()
        target = session.scalar(select(User).where(User.email == email)) if email else None
        if target is None or target.status != "active":
            raise HTTPException(status_code=400, detail="could not add viewer")
        if target.id != p.created_by:  # the owner never has a row — no-op, 200
            already = session.scalar(
                select(ProfileViewer.user_id).where(
                    ProfileViewer.profile_id == p.id,
                    ProfileViewer.user_id == target.id,
                )
            )
            if already is None:
                session.add(ProfileViewer(profile_id=p.id, user_id=target.id))
                session.commit()
        rows = session.execute(
            select(User.id, User.name, User.email)
            .join(ProfileViewer, ProfileViewer.user_id == User.id)
            .where(ProfileViewer.profile_id == profile_id)
            .order_by(User.email)
        ).all()
    return _viewers_out(rows)


class ProfileVisibilityIn(BaseModel):
    # A Literal, so an unknown value is refused by the schema before it can reach
    # ck_profiles_visibility — the CHECK is the last line of defence, not the first.
    visibility: Literal["private", "org"]


class ProfileVisibilityOut(BaseModel):
    # Same union as the In model: the answer to a write is the same vocabulary as
    # the write, and the card derives its rendered state from this field.
    visibility: Literal["private", "org"]


@router.put("/profiles/{profile_id}/visibility", response_model=ProfileVisibilityOut)
def set_profile_visibility(
    request: Request,
    profile_id: int,
    body: ProfileVisibilityIn,
    user: User = Depends(get_current_user),  # noqa: B008
):
    sf = request.app.state.session_factory
    with sf() as session:
        p = _profile_for_edit(session, profile_id=profile_id, user=user)
        # Independent of the viewer list: going private keeps whoever was already
        # shared with, and going 'org' leaves their rows in place so that flipping
        # back does not silently drop them.
        p.visibility = body.visibility
        session.commit()
    return ProfileVisibilityOut(visibility=body.visibility)


class FunderOut(BaseModel):
    slug: str
    name: str
    open_calls: int = Field(description="Open calls from this funder right now.")
    included: bool = Field(description="This profile is matched against this funder's calls.")


class FundersOut(BaseModel):
    funders: list[FunderOut]


class FunderIn(BaseModel):
    included: bool = Field(description="True: match this profile against the funder's calls.")


@router.get("/profiles/{profile_id}/funders", response_model=FundersOut)
def list_profile_funders(
    request: Request,
    profile_id: int,
    user: User = Depends(get_current_user),  # noqa: B008
):
    sf = request.app.state.session_factory
    with sf() as session:
        _profile_for_edit(session, profile_id=profile_id, user=user)
        rows = list_funders(session, profile_id=profile_id)
    return FundersOut(funders=[FunderOut(**asdict(r)) for r in rows])


@router.put("/profiles/{profile_id}/funders/{slug}", response_model=FundersOut)
def set_profile_funder(
    request: Request,
    profile_id: int,
    slug: str,
    body: FunderIn,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """Per-user keys spec, Part 2 "Funder choice". ONE funder per request, so
    two tabs that each switch a different funder cannot undo each other. The
    profile row lock taken by _profile_for_edit runs two requests for one
    profile one after the other."""
    sf = request.app.state.session_factory
    ctx = FreshnessContext.from_settings(request.app.state.settings)
    with sf() as session:
        _profile_for_edit(session, profile_id=profile_id, user=user)
        try:
            change = set_funder_included(
                session, profile_id=profile_id, slug=slug, included=body.included, ctx=ctx
            )
        except UnknownFunderError:
            raise HTTPException(status_code=404, detail="unknown funder") from None
        rows = list_funders(session, profile_id=profile_id)
        session.commit()
    _logger.info(
        "profile.funder_changed",
        extra={
            "event": "profile_funder_changed",
            "profile_id": profile_id,
            "slug": slug,
            "included": body.included,
            "changed": change.changed,
            "dropped_jobs": change.dropped_jobs,
            "queued_jobs": change.queued_jobs,
        },
    )
    return FundersOut(funders=[FunderOut(**asdict(r)) for r in rows])


# --------------------------------------------------------------------------
# Handing a profile over: an OFFER the recipient accepts (per-user keys spec,
# Part 3; slice 3). The owner's two routes gate on _profile_for_edit. The
# recipient's two routes are authorized by the open offer addressed to them.
#
# Lock order, everywhere: the PROFILE row first (FOR UPDATE), then the offer.
# _profile_for_edit takes the profile lock for the owner's routes, and
# _open_offer_for_recipient takes it for the recipient's, so an accept, a
# withdraw and a decline on one profile run one at a time and cannot deadlock.
# --------------------------------------------------------------------------


class ProfileOfferIn(BaseModel):
    email: str
    keep_read_access: bool = False


_OFFER_REFUSED = "could not offer profile"
_OFFER_ALREADY_OPEN = "this profile already has an open offer"


@router.post("/profiles/{profile_id}/offer", response_model=ProfileOfferOut)
def offer_profile(
    request: Request,
    profile_id: int,
    body: ProfileOfferIn,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """Offer this profile to another user. NOTHING about the profile changes:
    the owner stays the owner, and keeps paying for its matching, until the
    recipient accepts (spec Part 3, steps 1-2).

    ONE generic 400 for an unknown, inactive or current-owner recipient, as the
    one-step transfer it replaced (PUT /owner, removed 2026-12-07) had: this
    route is not a directory of who has an account. No name check here. A
    name clash is the recipient's to resolve when they accept, so the sender
    learns nothing about the recipient's profiles (tests/test_api_profile_name_privacy.py, gate 11).
    """
    sf = request.app.state.session_factory
    try:
        with sf() as session:
            p = _profile_for_edit(session, profile_id=profile_id, user=user)
            email = (body.email or "").strip().lower()
            target = session.scalar(select(User).where(User.email == email)) if email else None
            if target is None or target.status != "active" or target.id == p.created_by:
                raise HTTPException(status_code=400, detail=_OFFER_REFUSED)
            already_open = session.scalar(
                select(ProfileHandoverOffer.id).where(
                    ProfileHandoverOffer.profile_id == p.id,
                    ProfileHandoverOffer.status == "open",
                )
            )
            if already_open is not None:
                raise HTTPException(status_code=409, detail=_OFFER_ALREADY_OPEN)
            offer = ProfileHandoverOffer(
                profile_id=p.id,
                from_user_id=p.created_by,
                to_user_id=target.id,
                offered_by_user_id=user.id,
                keep_read_access=body.keep_read_access,
            )
            session.add(offer)
            session.commit()
            session.refresh(offer)
            out = ProfileOfferOut.model_validate(
                {
                    "id": offer.id,
                    "status": offer.status,
                    "to_email": target.email,
                    "created_at": offer.created_at,
                }
            )
    except IntegrityError as e:
        # The partial unique index: a second open offer that got past the check
        # above. Unreachable while _profile_for_edit holds the row lock; kept so
        # a later change to that lock fails as a 409, not a 500.
        raise HTTPException(status_code=409, detail=_OFFER_ALREADY_OPEN) from e
    return out


@router.delete("/profiles/{profile_id}/offer", response_model=ProfileOfferOut)
def withdraw_profile_offer(
    request: Request,
    profile_id: int,
    offer_id: int,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """The owner (or an admin) takes back the offer the card shows.

    `offer_id` (a query parameter) names THAT offer. Without it, a tab still
    showing an offer withdrawn elsewhere took back whatever was open now,
    which could be a newer offer to someone else (outside review 2026-12-07).
    The offer is read after _profile_for_edit has locked the profile row, so
    this cannot interleave with an accept. 404 for an id that is not an offer
    on this profile; 409 for one that is no longer open. Nothing about the
    profile changes."""
    sf = request.app.state.session_factory
    with sf() as session:
        p = _profile_for_edit(session, profile_id=profile_id, user=user)
        offer = session.get(ProfileHandoverOffer, offer_id)
        if offer is None or offer.profile_id != p.id:
            raise HTTPException(status_code=404, detail="offer not found")
        if offer.status != "open":
            raise HTTPException(status_code=409, detail="this offer is no longer open")
        offer.status, offer.resolved_at = "withdrawn", datetime.now(UTC)
        to_email = session.scalar(select(User.email).where(User.id == offer.to_user_id))
        session.commit()
        out = ProfileOfferOut.model_validate(
            {
                "id": offer.id,
                "status": "withdrawn",
                "to_email": to_email,
                "created_at": offer.created_at,
            }
        )
    return out


class OfferAcceptOut(BaseModel):
    """`outgoing_lost_read` is the REALIZED outcome for the previous owner,
    computed after any keep-read-access row is written -- unlike the
    same-named field on `GET /api/profiles/{id}`, which is the hypothetical
    asked BEFORE the act (D17)."""

    profile_id: int
    owner: ProfileViewerOut
    outgoing_lost_read: bool


class OfferDeclineOut(BaseModel):
    id: int
    status: Literal["declined"]


_NAME_CLASH = "You already own a profile with this name. Rename yours, then accept."


def _open_offer_for_recipient(
    session, *, offer_id: int, user: User
) -> tuple[Profile, ProfileHandoverOffer]:
    """The open offer `user` may answer, with its PROFILE row locked.

    404 for an offer that does not exist or is not addressed to `user`: one
    answer for both, so offer ids are not an oracle. 409 for an offer that is
    no longer open, or whose profile was deleted.

    The first read only finds the profile id. Then the profile row is locked
    (the same lock _profile_for_edit takes, so an accept and a withdraw run one
    at a time), and only THEN is the offer read again for its status, with
    populate_existing: the first read put the row in this session's identity
    map, and without populate_existing the second read hands back the stale
    object and misses a withdraw that committed while this request waited.
    """
    first = session.get(ProfileHandoverOffer, offer_id)
    if first is None or first.to_user_id != user.id:
        raise HTTPException(status_code=404, detail="offer not found")
    p = session.execute(
        select(Profile).where(Profile.id == first.profile_id).with_for_update()
    ).scalar_one()
    offer = session.execute(
        select(ProfileHandoverOffer)
        .where(ProfileHandoverOffer.id == offer_id)
        .execution_options(populate_existing=True)
    ).scalar_one()
    if offer.status != "open" or p.is_active is False:
        raise HTTPException(status_code=409, detail="this offer is no longer open")
    return p, offer


@router.post("/profile-offers/{offer_id}/accept", response_model=OfferAcceptOut)
def accept_profile_offer(
    request: Request,
    offer_id: int,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """The recipient accepts: ownership moves, in ONE transaction.

    Ownership is load-bearing in SEVEN places -- `readable_profile_ids`'s owner
    arm (web/profile_access.py), `_profile_for_edit`, `get_profile`,
    `update_profile`, `replace_profile_viewers`, `add_profile_viewer`, and
    `get_call_detail`'s profile resolution (web/api/calls.py) -- which is why
    this is one transaction and not four endpoints.

    A name clash (the recipient already owns an active profile with this name,
    which uq_profiles_active_owner_name forbids) is told to the RECIPIENT, who
    knows their own profile names, and the offer stays open. The pre-check
    gives the message; the IntegrityError converter catches the race where the
    recipient creates a same-named profile meanwhile. It wraps the whole
    `with` block, not session.commit(): the breach surfaces at the next
    AUTOFLUSH, several statements before any commit.

    Not extracted into a helper: tests/architecture/
    test_profile_access_single_source.py exempts THIS function by name from the
    ProfileViewer ban, because it moves viewer rows.
    """
    sf = request.app.state.session_factory
    try:
        with sf() as session:
            p, offer = _open_offer_for_recipient(session, offer_id=offer_id, user=user)
            clash = session.scalar(
                select(Profile.id).where(
                    Profile.created_by == user.id,
                    Profile.name == p.name,
                    Profile.is_active.is_(True),
                )
            )
            if clash is not None:
                raise HTTPException(status_code=409, detail=_NAME_CLASH)

            target = session.get(User, user.id)
            # Never None: Profile.created_by is nullable=False with
            # ondelete="RESTRICT", so a referenced user row cannot be deleted.
            outgoing = session.get(User, p.created_by)

            # 1. The new owner may already hold a viewer row. Delete it so the
            # ProfileViewer invariant "the owner never has a row"
            # (db/models/profiles.py) stays true.
            session.execute(
                delete(ProfileViewer).where(
                    ProfileViewer.profile_id == p.id,
                    ProfileViewer.user_id == target.id,
                )
            )

            # 2. Move ownership.
            p.created_by = target.id

            # 3. Give the new owner a subscription, mirroring profiles/create.py.
            # NEVER touch the old owner's row: deleting it destroys their
            # digest_enabled choice beyond a re-share's ability to restore it,
            # and digest/assemble.py already filters the digest through
            # readable_profile_ids.
            already_subscribed = session.scalar(
                select(Subscription.user_id).where(
                    Subscription.user_id == target.id,
                    Subscription.profile_id == p.id,
                )
            )
            if already_subscribed is None:
                session.add(Subscription(user_id=target.id, profile_id=p.id, digest_enabled=True))

            # 4. Keep the old owner's read access if the offer asked for it.
            # Computed AFTER step 2. outgoing.id != target.id always holds:
            # ck_profile_handover_offers_not_to_self.
            if offer.keep_read_access:
                already_viewer = session.scalar(
                    select(ProfileViewer.user_id).where(
                        ProfileViewer.profile_id == p.id,
                        ProfileViewer.user_id == outgoing.id,
                    )
                )
                if already_viewer is None:
                    session.add(ProfileViewer(profile_id=p.id, user_id=outgoing.id))

            # A default_profile_id the old owner can no longer read must not
            # keep pointing their dashboard at a profile they cannot open.
            outgoing_lost_read = not can_read_profile(session, outgoing, p.id)
            if outgoing_lost_read and outgoing.default_profile_id == p.id:
                outgoing.default_profile_id = None

            offer.status, offer.resolved_at = "accepted", datetime.now(UTC)
            session.commit()
            owner_out = ProfileViewerOut(user_id=target.id, name=target.name, email=target.email)
            accepted_id = p.id
    except IntegrityError as e:
        raise HTTPException(status_code=409, detail=_NAME_CLASH) from e

    return OfferAcceptOut(
        profile_id=accepted_id, owner=owner_out, outgoing_lost_read=outgoing_lost_read
    )


@router.post("/profile-offers/{offer_id}/decline", response_model=OfferDeclineOut)
def decline_profile_offer(
    request: Request,
    offer_id: int,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """The recipient says no. Nothing about the profile changes; the sender
    sees "declined" and nothing more."""
    sf = request.app.state.session_factory
    with sf() as session:
        _p, offer = _open_offer_for_recipient(session, offer_id=offer_id, user=user)
        offer.status, offer.resolved_at = "declined", datetime.now(UTC)
        session.commit()
    return OfferDeclineOut(id=offer_id, status="declined")
