
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from geoalchemy2 import Geography, Geometry
from geoalchemy2.elements import WKBElement
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.election import (
        ElectionConstituencyPollingUnit,
        ElectionCoverage,
    )


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class GeopoliticalZone(TimestampMixin, Base):
    """One of Nigeria's six geopolitical zones (North Central ... South West)."""

    __tablename__ = "geopolitical_zones"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    code: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)  # NC, NE, NW, SE, SS, SW
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)

    states: Mapped[list["State"]] = relationship(back_populates="zone")


class State(TimestampMixin, Base):
    __tablename__ = "states"

    __table_args__ = (
        CheckConstraint("btrim(code) <> ''", name="ck_states_code_not_empty"),
        CheckConstraint("btrim(name) <> ''", name="ck_states_name_not_empty"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    code: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)

    boundary: Mapped[WKBElement | None] = mapped_column(
        Geometry("MULTIPOLYGON", srid=4326, spatial_index=True),
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    lgas: Mapped[list["LGA"]] = relationship(back_populates="state")
    zone_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("geopolitical_zones.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    zone: Mapped["GeopoliticalZone | None"] = relationship(back_populates="states")


class SenatorialDistrict(TimestampMixin, Base):
    __tablename__ = "senatorial_districts"
    __table_args__ = (UniqueConstraint("state_id", "code", name="uq_senatorial_districts_state_code"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    state_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("states.id", ondelete="RESTRICT"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(150), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)


class FederalConstituency(TimestampMixin, Base):
    """House of Representatives seat. Made of wards (Ward.federal_constituency_id);
    it may cross LGAs and even senatorial districts, so never assume it sits in one."""

    __tablename__ = "federal_constituencies"
    __table_args__ = (UniqueConstraint("state_id", "code", name="uq_federal_constituencies_state_code"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    state_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("states.id", ondelete="RESTRICT"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(150), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)


class StateConstituency(TimestampMixin, Base):
    """State House of Assembly seat. Made of wards (Ward.state_constituency_id);
    it may cross LGAs. The FCT has none."""

    __tablename__ = "state_constituencies"
    __table_args__ = (UniqueConstraint("state_id", "code", name="uq_state_constituencies_state_code"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid())
    state_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("states.id", ondelete="RESTRICT"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(150), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)


class LGA(TimestampMixin, Base):
    __tablename__ = "lgas"

    __table_args__ = (
        UniqueConstraint("state_id", "code", name="uq_lgas_state_code"),
        CheckConstraint("btrim(code) <> ''", name="ck_lgas_code_not_empty"),
        CheckConstraint("btrim(name) <> ''", name="ck_lgas_name_not_empty"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    state_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("states.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)

    boundary: Mapped[WKBElement | None] = mapped_column(
        Geometry("MULTIPOLYGON", srid=4326, spatial_index=True),
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    state: Mapped["State"] = relationship(back_populates="lgas")
    wards: Mapped[list["Ward"]] = relationship(back_populates="lga")
    senatorial_district_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("senatorial_districts.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    # Only when the whole LGA is in one federal constituency; the ward's link
    # (Ward.federal_constituency_id) is the one to use.
    federal_constituency_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("federal_constituencies.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    senatorial_district: Mapped["SenatorialDistrict | None"] = relationship()
    federal_constituency: Mapped["FederalConstituency | None"] = relationship()


class Ward(TimestampMixin, Base):
    __tablename__ = "wards"

    __table_args__ = (
        UniqueConstraint("lga_id", "code", name="uq_wards_lga_code"),
        CheckConstraint("btrim(code) <> ''", name="ck_wards_code_not_empty"),
        CheckConstraint("btrim(name) <> ''", name="ck_wards_name_not_empty"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    lga_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lgas.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)

    boundary: Mapped[WKBElement | None] = mapped_column(
        Geometry("MULTIPOLYGON", srid=4326, spatial_index=True),
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    lga: Mapped["LGA"] = relationship(back_populates="wards")
    polling_units: Mapped[list["PollingUnit"]] = relationship(
        back_populates="ward"
    )
    # Each ward is in one federal and one state constituency (none in the FCT).
    federal_constituency_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("federal_constituencies.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    state_constituency_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("state_constituencies.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    federal_constituency: Mapped["FederalConstituency | None"] = relationship()
    state_constituency: Mapped["StateConstituency | None"] = relationship()


class PollingUnit(TimestampMixin, Base):
    __tablename__ = "polling_units"

    __table_args__ = (
        UniqueConstraint(
            "ward_id",
            "code",
            name="uq_polling_units_ward_code",
        ),
        CheckConstraint(
            "btrim(code) <> ''",
            name="ck_polling_units_code_not_empty",
        ),
        CheckConstraint(
            "btrim(name) <> ''",
            name="ck_polling_units_name_not_empty",
        ),
        UniqueConstraint("full_code", name="uq_polling_units_full_code"),
        CheckConstraint(
            "full_code ~ '^[0-9]{2}-[0-9]{2}-[0-9]{2}-[0-9]{3}$'",
            name="ck_polling_units_full_code_format",
        ),
        CheckConstraint(
            "registered_voters IS NULL OR registered_voters >= 0",
            name="ck_polling_units_registered_voters_non_negative",
        ),
        Index("ix_polling_units_name", "name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    ward_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wards.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    # Full INEC code as text, e.g. "031-12-02-006". Never a number.
    full_code: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    registered_voters: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )

    location: Mapped[WKBElement | None] = mapped_column(
        Geography(
            geometry_type="POINT",
            srid=4326,
            spatial_index=True,
        ),
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    ward: Mapped["Ward"] = relationship(back_populates="polling_units")
    election_coverages: Mapped[list["ElectionCoverage"]] = relationship(
        back_populates="polling_unit",
        passive_deletes=True,
    )
    constituency_memberships: Mapped[
        list["ElectionConstituencyPollingUnit"]
    ] = relationship(
        back_populates="polling_unit",
        passive_deletes=True,
    )
