"""Park model representing public parks and gardens managed in ParkCare."""

from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError

from app.extensions import db


DEFAULT_PARKS = (
    {
        "name": "Emerald Grove Central Park",
        "location": "Downtown Civic District",
        "latitude": 40.7829,
        "longitude": -73.9654,
        "description": "Main municipal park with walking trails, amphitheater, and children's playground.",
    },
    {
        "name": "Riverside Botanical Garden",
        "location": "West Riverfront",
        "latitude": 40.7903,
        "longitude": -73.9742,
        "description": "Landscaped riverside gardens, flower beds, and shaded seating walkways.",
    },
    {
        "name": "Oakwood Community Commons",
        "location": "North Oakwood Avenue",
        "latitude": 40.7764,
        "longitude": -73.9581,
        "description": "Neighborhood park featuring sports courts, benches, and picnic areas.",
    },
    {
        "name": "Meadowbrook Eco Park",
        "location": "East Meadow Lane",
        "latitude": 40.7712,
        "longitude": -73.9725,
        "description": "Native plant reserve, rainwater pond, and pedestrian boardwalk.",
    },
    {
        "name": "Sunview Children's Park",
        "location": "South Elm Street",
        "latitude": 40.7685,
        "longitude": -73.9619,
        "description": "Family park with swings, climbing structures, and perimeter lighting.",
    },
)


class Park(db.Model):
    """Represents a public park or garden selectable in complaint submissions."""

    __tablename__ = "parks"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), unique=True, nullable=False)
    location = db.Column(db.String(200), nullable=False)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    description = db.Column(db.Text, nullable=True)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    complaints = db.relationship("Complaint", back_populates="park", lazy="dynamic")

    def __repr__(self) -> str:
        return f"<Park id={self.id} name={self.name!r}>"


def seed_default_parks() -> None:
    """Populate initial parks idempotently without failing under concurrent startup."""
    existing_names = {row[0] for row in db.session.query(Park.name).all()}
    missing = [park_data for park_data in DEFAULT_PARKS if park_data["name"] not in existing_names]
    if not missing:
        return

    for park_data in missing:
        db.session.add(Park(**park_data))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
