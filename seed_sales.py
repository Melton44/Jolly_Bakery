"""
Sales routes, drivers and sales persons, loaded from the printed route sheet.

  * seed_sales()                  - first-time import. Does nothing if Sales staff already exist.
  * repair_sales_from_sheet()     - one-off fix for a database that was seeded with the old, wrong data.
                                    Run it with:   python seed_sales.py

Commission rates are stored as PERCENTS (2.0 means 2%), matching the rest of the app.
"""
from decimal import Decimal
from models import db, Employee

# (route, commission %, driver, sales person or None)
ROUTE_SHEET = [
    ("KAPSET", 2.0, "DANCUN KOECH", None),
    ("KERICHO TOWN", 2.0, "ERICK KIPCHIRCHIR", None),
    ("KISII", 1.0, "VINCENT KOECH", "JANETH CHEPKIRUI"),
    ("KIPKELION", 1.0, "GILBERT KOECH", "CLARA CHESANG"),
    ("NAROK", 1.0, "GEDION LANGAT", "PETER KIPROTICH"),
    ("NANDI", 1.0, "FESTUS CHERUIYOT", "MILFRED CHEBET"),
    ("NAKURU", 1.0, "ANDREW SIMOTWO", "AMOS KIRUI"),
    ("BELGUT", 2.0, "WESLY CHEPKWONY", None),
    ("MULOT", 1.0, "VINCENT CHELULE", "ERICK CHEBUSIT"),
    ("NDANAI", 1.0, "RONALD KOROS", "GLADYS CHEPKEMOI"),
    ("RAVINE", 1.0, "BENJAMIN RUTTO", "JOY CHEPNGENO"),
    ("MOLO/OLENG", 1.0, "MOSES LANGAT", "WELDON BETT"),
    ("SONDU", 1.0, "BENARD KEMBOI", "EDWARD KOROS"),
    ("KOIWA", 1.0, "RICHARD KOECH", "VICTOLINE CHEPTOO"),
    ("NYAMIRA", 1.0, "SIMON RONO", "KELVIN KIMUTAI"),
    ("OYUGIS", 1.0, "BENARD KIPKORIR", "HILDA CHEMUTAI"),
    ("MAUCHE", 1.0, "EMMANUEL KIPROTICH", "SAMWEL KOSKEI"),
    ("KILIGORIS", 1.0, "FAUSTINE JUMA", "DENIS BORE"),
    ("CHEPSEON", 2.0, "VINCENT KIRUI", None),
    ("RONGAI", 1.0, "LEONARD CHEPKWONY", "JOYCE CHEBET"),
    ("KENYENYA", 1.0, "NICHOLAS TUEI", "DOMINIC BETT"),
    ("KABIANGA", 2.0, "DAVIS LANGAT", None),
    ("KERICHO TUKTUK", 2.0, "BRIAN KIPKORIR", None),
    ("LITEIN", 2.0, "EMMANUEL KIGEN", None),
    ("KABUJOI", 1.0, "JOSEPH KIPSANG", "BENJAMIN KORIR"),
    ("KAPSABET", 1.0, "SILAS KIPKOSKEI", "BRIAN KIPTOO"),
    ("OLOLUNG'A", 2.0, "KELVIN KIPARUS", None),
    ("NANDI TOWN", 2.0, "DANCUN TOO", None),
    ("KESSES", 1.0, "EVANS LANGAT", "VICODY CHEPNGENO"),
    ("SOGHO", 1.0, "DAVID KONES", "BENARD TANGUS"),
    ("MULOT-TOWN", 2.0, "TOBIAS", None),
    ("LEMEK", 1.0, "KENETH CHERUIYOT", "WYCLIFFE"),
    ("CHEPTULU", 1.0, "RICHARD SEREM", "GLADYS JEPTOO"),
    ("CHEBOLE", 1.0, "NICHOLAS BETT", "SHEILA CHEPNGENO"),
    ("BOMET TOWN", 2.0, "ISMAEL KIPROTICH", None),
    ("SUNEKA", 1.0, "JONAH KIPKORIR", "BRIAN KIPNGENO"),
    ("NYAMATARO", 1.0, "GEDION LANGAT", "ROCKSON KIPROTICH"),
    ("RONGO/MINYINGWA", 2.0, "BENARD TALAAM", None),
    ("NDULELE", 1.5, "WESLY NGENO", "ROBERT KIRUI"),
    ("MIGORI", 2.0, "MICHAEL TONUI", None),
    ("MUMIAS", 2.0, "NICKSON TUEI", None),
    ("LOITA", 3.0, "RAPHAEL KOECH", None),
    ("NAROK SHOP", 3.0, "NICHOLAS KIBET", None),   # fixed rate, see FIXED_ROUTES
    ("NANDI SHOP", 3.0, "DOREEN CHEMUTAI", None),
    ("MULOT SHOP", 2.0, "MICHAEL YEGON", None),
    ("KISII SHOP", 2.0, "DOMINIC KIBET", None),    # fixed rate, see FIXED_ROUTES
]

# These two are paid a fixed daily rate (KES), not commission
FIXED_ROUTES = {"NAROK SHOP": 520, "KISII SHOP": 520}


def build_specs():
    """Every employee that should exist, as dicts ready for Employee(**spec)."""
    specs = []
    for idx, (route, pct, driver, salesperson) in enumerate(ROUTE_SHEET, start=1):
        fixed = FIXED_ROUTES.get(route)
        if driver:
            specs.append(dict(
                id=f"DRV-{idx:02d}", name=driver, category="Sales", active=True,
                pay_type='daily' if fixed else 'commission',
                daily_rate=Decimal(str(fixed)) if fixed else Decimal('0'),
                route=route,  # fixed-rate staff keep their shop name here
                sales_role=None if fixed else 'Driver',
                commission_rate=Decimal('0') if fixed else Decimal(str(pct)),
            ))
        if salesperson:
            specs.append(dict(
                id=f"SLS-{idx:02d}", name=salesperson, category="Sales", active=True,
                pay_type='commission', daily_rate=Decimal('0'),
                route=route, sales_role='Salesperson',
                commission_rate=Decimal(str(pct)),
            ))
    return specs


def seed_sales():
    """First-time import of the route sheet."""
    if Employee.query.filter_by(category='Sales').count() > 0:
        return  # already seeded

    for spec in build_specs():
        db.session.add(Employee(**spec))
    db.session.commit()
    print("Seeded all Sales routes, drivers and sales persons.")


def repair_sales_from_sheet():
    """
    Bring an already-seeded database in line with the sheet, keeping the same IDs
    (so attendance already marked stays attached to the same ID).
      - fixes names / routes / roles that were shifted
      - stores commission as a percent
      - makes Nicholas Kibet and Dominic Kibet fixed-rate (KES 520)
      - marks IDs that should not exist (e.g. a sales person on a route that has none) as Inactive
    It resets those fields to the sheet's values, so run it once, before you start editing rates in the app.
    """
    specs = build_specs()
    wanted = {s['id'] for s in specs}
    changed = 0

    for spec in specs:
        emp = db.session.get(Employee, spec['id'])
        if not emp:
            db.session.add(Employee(**spec))
            changed += 1
            continue
        for field, value in spec.items():
            if field != 'id':
                setattr(emp, field, value)
        changed += 1

    retired = 0
    for idx in range(1, len(ROUTE_SHEET) + 1):
        for prefix in ("DRV", "SLS"):
            emp_id = f"{prefix}-{idx:02d}"
            if emp_id not in wanted:
                emp = db.session.get(Employee, emp_id)
                if emp and emp.active:
                    emp.active = False
                    retired += 1

    db.session.commit()
    print(f"Sales repaired: {changed} employees updated/created, {retired} marked inactive.")


if __name__ == '__main__':
    from app import app
    with app.app_context():
        repair_sales_from_sheet()