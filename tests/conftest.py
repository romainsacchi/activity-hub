import pandas as pd
import pytest

# Keep in sync with bwutils.pandas_semantics.apply_pandas_3_semantics.
if int(str(pd.__version__).split(".")[0]) < 3:
    pd.options.mode.copy_on_write = True
    pd.options.future.infer_string = True

from bw2data.tests import bw2test

from fixtures.bw_helpers import (
    register_parameter_setup,
    write_calculation_setup,
    write_functional_database,
    write_method,
)

@pytest.fixture
@bw2test
def mc_project():
    """
    Minimal functional_sqlite project for Monte Carlo uncertainty tests.
    """
    from fixtures.monte_carlo import (
        CALCULATION_SETUP,
        CALCULATION_SETUP_NAME,
        DATABASE,
        METHOD,
        METHOD_NAME,
    )

    write_functional_database("mc", DATABASE, process=True)
    write_method(METHOD_NAME, METHOD, process=True)
    write_calculation_setup(CALCULATION_SETUP_NAME, CALCULATION_SETUP)
    yield CALCULATION_SETUP_NAME


@pytest.fixture(scope="module")
@bw2test
def lcia_overview_project():
    """LCIA overview DB sized for current consumers (1×1 / 3×3), once per module.

    Full 10×10 fixture data remains available via ``fixtures.lcia_overview`` for
    local/scripts use; CI tests only need the small setups.
    """
    from fixtures.lcia_overview import (
        CALCULATION_SETUPS,
        DATABASE_NAME,
        build_database,
        build_methods,
    )

    write_functional_database(
        DATABASE_NAME, build_database(n_products=3), process=True
    )
    for method_key, cfs in build_methods(n_methods=3).items():
        write_method(method_key, cfs, process=True)
    for cs_name in ("lcia_1x1", "lcia_3x3", "lcia_3x3_neg"):
        write_calculation_setup(cs_name, CALCULATION_SETUPS[cs_name])
    yield DATABASE_NAME


@pytest.fixture
@bw2test
def basic_project():
    """Brightway inventory, method, and calculation setup for scientific tests."""
    from fixtures.basic import CALCULATION_SETUP, DATABASE, METHOD

    # signal=False: DATABASE includes formula ``5+5``; a write signal would index
    # parameterized flows under ``str(activity.id)`` and break later
    # ``new_activity_parameters(..., "test_group")`` (Cross group activity).
    db = write_functional_database(
        "basic", DATABASE, process=False, mark_dirty=True, signal=False
    )
    write_method("basic_method", METHOD, process=False)
    write_calculation_setup("basic_calculation_setup", CALCULATION_SETUP)
    yield db


@pytest.fixture
@bw2test
def mc_project_with_parameters():
    """
    Like ``mc_project`` but with uncertain parameter ``bio_amount`` on the main biosphere exchange.
    """
    from fixtures.monte_carlo import (
        CALCULATION_SETUP,
        CALCULATION_SETUP_NAME,
        DATABASE_NAME,
        DATABASE_WITH_PARAMETER_FORMULA,
        METHOD,
        METHOD_NAME,
        PARAMETER_SETUP,
    )

    write_functional_database(
        "mc", DATABASE_WITH_PARAMETER_FORMULA, process=True, signal=False
    )
    register_parameter_setup(DATABASE_NAME, PARAMETER_SETUP)
    write_method(METHOD_NAME, METHOD, process=True)
    write_calculation_setup(CALCULATION_SETUP_NAME, CALCULATION_SETUP)
    yield CALCULATION_SETUP_NAME
