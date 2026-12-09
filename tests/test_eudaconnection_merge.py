"""Regression tests for merging partial EUDA data files.

The EU Data Act portal delivers *partial* files: each downloaded file only
contains a subset of the vehicle's data fields. Before this fix,
``EUDAConnection.extractInformationFromFile`` replaced ``currentData``
wholesale with the contents of the newest file, so any field missing from
that particular file (e.g. state of charge, charging state) would appear as
"unknown" in Home Assistant even though a previous file had reported a valid
value minutes earlier.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace


PACKAGE_DIR = (
    Path(__file__).parents[1] / "custom_components" / "get_euda_data" / "get_euda_data"
)


def _load_package():
    """Load the get_euda_data package so relative imports in eudaconnection.py work."""
    package_name = "get_euda_data_under_test"
    if package_name in sys.modules:
        return sys.modules[package_name + ".eudaconnection"]

    package = ModuleType(package_name)
    package.__path__ = [str(PACKAGE_DIR)]
    sys.modules[package_name] = package

    spec = importlib.util.spec_from_file_location(
        package_name + ".eudaconnection", PACKAGE_DIR / "eudaconnection.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[package_name + ".eudaconnection"] = module
    spec.loader.exec_module(module)
    return module


def _write_data_file(
    directory: Path,
    vin: str,
    timestamp: str,
    fields: dict,
    field_timestamps: dict | None = None,
) -> Path:
    """Write a minimal EUDA-style JSON file with the given key/value fields."""
    field_timestamps = field_timestamps or {}
    data = {
        "vin": vin,
        "user_id": "test-user",
        "Data": [
            {
                "key": key,
                "dataFieldName": key,
                "value": value,
                **(
                    {"timestampUtc": field_timestamps[key]}
                    if key in field_timestamps
                    else {}
                ),
            }
            for key, value in fields.items()
        ],
    }
    path = directory / f"{vin}_{timestamp}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class MergePartialEudaFilesTests(unittest.TestCase):
    def test_out_of_order_files_without_field_timestamps(self):
        soc = "battery_state_report.soc"
        mileage = "mileage.value"
        with tempfile.TemporaryDirectory() as tmpdir:
            directory = Path(tmpdir)
            vin = "TESTVEHICLE000001"
            newer = _write_data_file(directory, vin, "20260102080000", {soc: "42"})
            older = _write_data_file(
                directory, vin, "20260101080000", {soc: "67", mileage: "1200"}
            )
            newest = _write_data_file(
                directory, vin, "20260102090000", {mileage: "1201"}
            )
            fields = self._extract(newer, newest, older)
            self.assertEqual(fields, {soc: "42", mileage: "1201"})

    def test_field_timestamp_takes_precedence_over_the_file_timestamp(self):
        soc = "battery_state_report.soc"
        with tempfile.TemporaryDirectory() as tmpdir:
            directory = Path(tmpdir)
            vin = "TESTVEHICLE000001"
            untimed = _write_data_file(
                directory, vin, "20260102080000", {soc: "42"}
            )
            late_report = _write_data_file(
                directory,
                vin,
                "20260102090000",
                {soc: "67"},
                {soc: "2026-01-01T08:00:00.000Z"},
            )
            self.assertEqual(self._extract(untimed, late_report), {soc: "42"})
            self.assertEqual(self._extract(late_report, untimed), {soc: "42"})

    def _extract(self, *paths: Path) -> dict:
        eudaconnection = _load_package()
        directory = paths[0].parent
        conn = eudaconnection.EUDAConnection(
            session=None,
            hass=SimpleNamespace(config=SimpleNamespace(path=directory.joinpath)),
        )

        async def run():
            with os.scandir(directory) as entries:
                files = {entry.name: entry for entry in entries}
            for path in paths:
                self.assertTrue(await conn.extractInformationFromFile(files[path.name]))

        asyncio.run(run())
        vin = eudaconnection.GetVINFromFileName(paths[0].name)
        return {
            element["key"]: element["value"]
            for element in conn.currentData[vin]["Data"]
        }

    def test_field_missing_from_newest_file_keeps_its_last_known_value(self):
        eudaconnection = _load_package()

        with tempfile.TemporaryDirectory() as tmpdir:
            cwd = os.getcwd()
            os.chdir(tmpdir)
            try:
                conn = eudaconnection.EUDAConnection(session=None)
                vin = "VSSZZZKS0VR003238"

                # First file: reports state_of_charge and mileage.
                older = _write_data_file(
                    Path(tmpdir),
                    vin,
                    "20260807081336",
                    {
                        "battery_state_report.soc": "70",
                        "mileage.value": "1413",
                    },
                )
                # Second, newer file: only reports mileage (soc is absent, as
                # happens with real partial EUDA files).
                newer = _write_data_file(
                    Path(tmpdir),
                    vin,
                    "20260810065604",
                    {
                        "mileage.value": "1458",
                    },
                )

                async def run():
                    for path in (older, newer):
                        with os.scandir(path.parent) as entries:
                            entry = next(
                                e for e in entries if e.name == path.name
                            )
                            self.assertTrue(
                                await conn.extractInformationFromFile(entry)
                            )

                asyncio.run(run())

                fields = {
                    element["key"]: element["value"]
                    for element in conn.currentData[vin]["Data"]
                }

                # The newer file's own field must win.
                self.assertEqual(fields["mileage.value"], "1458")
                # The field absent from the newer file must NOT disappear -
                # it should still carry the last known value instead of the
                # sensor going "unknown" in Home Assistant.
                self.assertEqual(fields["battery_state_report.soc"], "70")
            finally:
                os.chdir(cwd)


if __name__ == "__main__":
    unittest.main()
