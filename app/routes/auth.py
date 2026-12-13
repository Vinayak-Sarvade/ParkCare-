"""Authentication routes for registration, login, and logout."""

import re

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.user import VALID_ROLES, User
from app.utils.auth import get_dashboard_url


auth_bp = Blueprint("auth", __name__)

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LENGTH = 6


def _validate_registration_form(form_data: dict[str, str]) -> list[str]:
    """Validate registration fields and return a list of user-facing errors."""
    errors: list[str] = []
    full_name = form_data["full_name"]
    email = form_data["email"]
    role = form_data["role"]
    password = form_data["password"]
    confirm_password = form_data["confirm_password"]

    if not full_name:
        errors.append("Full name is required.")
    elif len(full_name) < 2 or len(full_name) > 120:
        errors.append("Full name must be between 2 and 120 characters.")

    if not email:
        errors.append("Email address is required.")
    elif len(email) > 150 or not EMAIL_PATTERN.match(email):
        errors.append("Please enter a valid email address.")

    if role not in VALID_ROLES:
        errors.append("Please select a valid role (citizen, admin, or worker).")

    if not password:
        errors.append("Password is required.")
    elif len(password) < MIN_PASSWORD_LENGTH:
        errors.append(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")

    if not confirm_password:
        errors.append("Please confirm your password.")
    elif password and password != confirm_password:
        errors.append("Passwords do not match.")

    return errors


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    """Register a new Citizen, Municipal Admin, or Maintenance Worker account."""
    if getattr(g, "current_user", None) is not None:
        return redirect(get_dashboard_url(g.current_user.role))

    form_values = {"full_name": "", "email": "", "role": "citizen"}

    if request.method == "POST":
        form_data = {
            "full_name": request.form.get("full_name", "").strip(),
            "email": request.form.get("email", "").strip().lower(),
            "role": request.form.get("role", "citizen").strip().lower(),
            "password": request.form.get("password", ""),
            "confirm_password": request.form.get("confirm_password", ""),
        }
        form_values = {
            "full_name": form_data["full_name"],
            "email": form_data["email"],
            "role": form_data["role"] if form_data["role"] in VALID_ROLES else "citizen",
        }

        errors = _validate_registration_form(form_data)
        if not errors and User.query.filter_by(email=form_data["email"]).first() is not None:
            errors.append("An account with this email address already exists.")

        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("auth/register.html", form_values=form_values, valid_roles=VALID_ROLES), 400

        user = User(
            full_name=form_data["full_name"],
            email=form_data["email"],
            role=form_data["role"],
        )
        user.set_password(form_data["password"])

        try:
            db.session.add(user)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("An account with this email address already exists.", "danger")
            return render_template("auth/register.html", form_values=form_values, valid_roles=VALID_ROLES), 400

        flash("Account created successfully! Please log in with your email and password.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register.html", form_values=form_values, valid_roles=VALID_ROLES)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate an existing user and redirect to their role dashboard."""
    if getattr(g, "current_user", None) is not None:
        return redirect(get_dashboard_url(g.current_user.role))

    email_value = ""
    has_users = User.query.first() is not None

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        email_value = email

        if not email or not password:
            flash("Both email address and password are required.", "danger")
            return render_template("auth/login.html", email_value=email_value, has_users=has_users), 400

        user = User.query.filter_by(email=email).first()
        if user is None or not user.check_password(password):
            flash("Invalid email address or password.", "danger")
            return render_template("auth/login.html", email_value=email_value, has_users=has_users), 401

        # Reset session state to prevent session fixation
        session.clear()
        session["user_id"] = user.id
        session["user_role"] = user.role

        flash(f"Welcome back, {user.full_name}!", "success")
        return redirect(get_dashboard_url(user.role))

    return render_template("auth/login.html", email_value=email_value, has_users=has_users)


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    """Clear the active user session and redirect to the login page."""
    session.clear()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("auth.login"))
