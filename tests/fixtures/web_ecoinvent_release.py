"""Build a small, synthetic ecoSpold2 archive for the real import pipeline."""

from io import BytesIO

from py7zr import SevenZipFile

_NAMESPACE = "http://www.EcoInvent.org/EcoSpold02"
_ROOT = "00000000-0000-0000-0000-000000000001"
_SUPPLIER = "00000000-0000-0000-0000-000000000002"
_ROOT_PRODUCT = "00000000-0000-0000-0000-000000000003"
_SUPPLIER_PRODUCT = "00000000-0000-0000-0000-000000000004"
_DUST = "00000000-0000-0000-0000-000000000005"


def _process(activity, name, flow, product, inputs):
    return f"""<ecoSpold xmlns="{_NAMESPACE}">
      <activityDataset>
        <activityDescription>
          <activity id="{activity}"><activityName>{name}</activityName></activity>
          <geography><shortname>CH</shortname></geography>
          <technology/>
          <timePeriod/>
        </activityDescription>
        <flowData>
          <intermediateExchange intermediateExchangeId="{flow}" amount="1" productionVolumeAmount="10">
            <name>{product}</name><unitName>kg</unitName><outputGroup>0</outputGroup>
          </intermediateExchange>
          {inputs}
        </flowData>
        <administrativeInformation><dataEntryBy/><dataGeneratorAndPublication/></administrativeInformation>
      </activityDataset>
    </ecoSpold>"""


def release_archive():
    demand = f"""<intermediateExchange intermediateExchangeId="{_SUPPLIER_PRODUCT}" activityLinkId="{_SUPPLIER}" amount="2">
      <name>Fixture supply</name><unitName>kg</unitName><inputGroup>5</inputGroup>
    </intermediateExchange>"""
    emission = f"""<elementaryExchange elementaryExchangeId="{_DUST}" amount="0.1">
      <name>Fixture dust</name><unitName>kg</unitName><outputGroup>4</outputGroup>
    </elementaryExchange>"""
    master = f"""<ElementaryExchanges xmlns="{_NAMESPACE}">
      <elementaryExchange id="{_DUST}">
        <name>Fixture dust</name><unitName>kg</unitName>
        <compartment><compartment>air</compartment><subcompartment>urban air close to ground</subcompartment></compartment>
      </elementaryExchange>
    </ElementaryExchanges>"""
    with BytesIO() as output:
        with SevenZipFile(output, "w") as archive:
            archive.writestr(master, "MasterData/ElementaryExchanges.xml")
            archive.writestr(_process(_ROOT, "Illustrative process", _ROOT_PRODUCT, "Fixture product", demand), f"datasets/{_ROOT}_{_ROOT_PRODUCT}.spold")
            archive.writestr(_process(_SUPPLIER, "Illustrative supplier", _SUPPLIER_PRODUCT, "Fixture supply", emission), f"datasets/{_SUPPLIER}_{_SUPPLIER_PRODUCT}.spold")
        return output.getvalue()


def implementation_workbook():
    from openpyxl import Workbook

    workbook = Workbook()
    factors = workbook.active
    factors.title = "CFs"
    factors.append(["Method", "Category", "Indicator", "Flow", "Compartment", "Subcompartment", "Amount", "Count"])
    factors.append(["Vendor", "Particles", "Total", "Fixture dust", "air", "urban air close to ground", 3, 1])
    indicators = workbook.create_sheet("Indicators")
    indicators.append(["Method", "Category", "Indicator", "Unit"])
    indicators.append(["Vendor", "Particles", "Total", "kg eq"])
    with BytesIO() as output:
        workbook.save(output)
        return output.getvalue()


def use_remote_release_fixture(directory):
    """Replace the licensed server responses, keeping release workbook discovery real."""
    from pathlib import Path

    import ecoinvent_interface

    path = Path(directory)

    class ReleaseFixture:
        def __init__(self, settings):
            assert settings.username == "fixture-user" and settings.password == "fixture-password"

        def list_versions(self):
            return ["3.12"]

        def list_system_models(self, version):
            assert version == "3.12"
            return ["cutoff"]

        def get_release(self, *, version, system_model, release_type, extract, fix_version):
            assert (version, system_model, extract, fix_version) == ("3.12", "cutoff", False, False)
            return path / "release"

        def list_extra_files(self, version):
            assert version == "3.12"
            return ["ecoinvent 3.12_LCIA_implementation.7z"]

        def get_extra(self, *, version, filename):
            assert filename in self.list_extra_files(version)
            return path

    ecoinvent_interface.EcoinventRelease = ecoinvent_interface.release.EcoinventRelease = ReleaseFixture
