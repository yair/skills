"""closeout unit-starters: what on disk can start a user unit, as systemd
itself resolves it. Hermetic: a temporary HOME with unit directories built
here, and fake `systemd-analyze` and `systemctl` first on PATH. The fake
systemctl answers from a JSON map, standing in for systemd's parser (it
returns dependencies already resolved, as the real one does)."""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_false_positives import SCRIPT, Base  # noqa: E402

FAKE_ANALYZE = '''#!/bin/sh
[ "$1 $2" = "--user unit-paths" ] || exit 2
[ -f "$FAKE_UNIT_PATHS_FAIL" ] && exit 1
cat "$FAKE_UNIT_PATHS"
'''

FAKE_SYSTEMCTL = '''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
assert a[:2] == ["--user", "show"], a
# The real systemctl would read a dash-leading name before "--" as options.
assert a[-2] == "--", a
name, props = a[-1], [a[i + 1] for i in range(2, len(a) - 2, 2) if a[i] == "-p"]
with open(os.environ["FAKE_SYSTEMCTL"]) as f:
    units = json.load(f)
# The CLI picks a random stand-in name (closeoutprobe<12 hex>); answer it
# as the fixtures' fixed one.
import re
fixed = re.sub(r"closeoutprobe[0-9a-f]{12}", "closeout-probe", name)
unit = units.get(name, units.get(fixed, {"LoadState": "not-found"}))
if isinstance(unit, dict) and fixed != name:
    unit = {k: (v.replace("closeout-probe", re.search(r"closeoutprobe[0-9a-f]{12}", name).group(0))
                if isinstance(v, str) else v) for k, v in unit.items()}
if unit == "FAIL":
    print("Failed to connect to bus", file=sys.stderr)
    sys.exit(1)
if unit == "SILENT":
    sys.exit(0)
if unit.get("LoadState") == "loaded":
    unit = {"NeedDaemonReload": "no", **unit}
for p in props:
    if p in unit:
        print(f"{p}={unit[p]}")
'''


FAKE_BUSCTL = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
assert a == ["--user", "--json=short", "get-property", "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
             "org.freedesktop.systemd1.Manager", "UnitPath"], a
if os.path.exists(os.environ.get("FAKE_MANAGER_FAIL", "/nonexistent")):
    sys.exit(1)
paths = os.environ["FAKE_MANAGER_PATHS"]
if not os.path.exists(paths):
    paths = os.environ.get("FAKE_MANAGER_DEFAULT", "")
    if not paths:
        sys.exit(1)
with open(paths) as f:
    data = [line.rstrip("\n") for line in f if line.strip()]
print(json.dumps({"type": "as", "data": data}))
'''


class UnitStarters(Base):
    def setUp(self):
        super().setUp()
        bindir = os.path.join(self.tmp.name, "bin")
        for name, body in (("systemd-analyze", FAKE_ANALYZE), ("systemctl", FAKE_SYSTEMCTL), ("busctl", FAKE_BUSCTL)):
            with open(os.path.join(bindir, name), "w") as f:
                f.write(body)
            os.chmod(os.path.join(bindir, name), 0o755)
        self.user = os.path.join(self.tmp.name, ".config", "systemd", "user")
        os.makedirs(self.user)
        self.missing = os.path.join(self.tmp.name, "no", "such", "dir")
        self.paths = os.path.join(self.tmp.name, "unit-paths")
        with open(self.paths, "w") as f:
            f.write(f"{self.user}\n{self.missing}\n")
        os.environ["FAKE_UNIT_PATHS"] = self.paths
        os.environ["FAKE_UNIT_PATHS_FAIL"] = os.path.join(self.tmp.name, "analyze-fails")
        # The manager's UnitPath (busctl): the analyzer's list unless this file exists.
        os.environ["FAKE_MANAGER_PATHS"] = os.path.join(self.tmp.name, "manager-paths")
        os.environ["FAKE_MANAGER_DEFAULT"] = self.paths
        os.environ["FAKE_MANAGER_FAIL"] = os.path.join(self.tmp.name, "manager-fails")
        self.map = os.path.join(self.tmp.name, "systemctl.json")
        os.environ["FAKE_SYSTEMCTL"] = self.map
        # Owners of .wants/ directories exist (systemd ships them); anything
        # else unknown comes back not-found, which is a problem.
        self.co.PROBE_INSTANCE = "closeout-probe"  # the checker picks a new one per run
        self.units = {"poll.service": {"LoadState": "loaded", "Names": "poll.service poll-alias.service"},
                      "default.target": {"LoadState": "loaded"}, "timers.target": {"LoadState": "loaded"}}
        self.save()

    def save(self):
        with open(self.map, "w") as f:
            json.dump(self.units, f)

    def unit(self, rel, props=None, body="[Unit]\n"):
        path = os.path.join(self.user, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(body)
        if props is not None:
            self.units[os.path.basename(rel)] = {"LoadState": "loaded", **props}
            self.save()
        return path

    def starters(self, unit="poll.service"):
        return self.co.unit_starters(unit)

    def test_dependencies_as_systemd_resolves_them_are_found(self):
        self.unit("poll.service")  # its own entry (with its alias) is already in the map
        self.unit("poll.timer", {"Triggers": "poll.service"})
        # `OnFailure = %p-handler.service` in backup.service, resolved by systemd
        self.unit("backup.service", {"OnFailure": "poll-handler.service"})
        self.unit("watcher.service", {"Wants": "other.service poll.service", "Requires": ""})
        self.unit("aliased.service", {"BindsTo": "poll-alias.service"})  # by its alias
        self.unit("quiet.service", {"Wants": "unrelated.service"})
        self.unit("poll-handler.service", {"LoadState": "loaded"})
        starters, problems = self.starters()
        self.assertEqual(problems, [])
        self.assertEqual(starters, [("aliased.service", "BindsTo", "poll-alias.service"),
                                    ("poll.timer", "Triggers", "poll.service"),
                                    ("watcher.service", "Wants", "poll.service")])
        self.assertEqual(self.starters("poll-handler.service")[0],
                         [("backup.service", "OnFailure", "poll-handler.service")])

    def test_requisite_and_part_of_start_nothing(self):
        # Requisite= fails when poll is inactive; PartOf= carries poll's stops
        # and restarts to observer. Neither starts poll.
        self.unit("observer.service", {"Requisite": "poll.service"})
        self.unit("follower.service", {"PartOf": "poll.service"})
        self.assertEqual(self.starters(), ([], []))
        r = self.cli("poll.service")
        self.assertEqual((r.returncode, r.stdout), (0, "no unit file on disk can start poll.service\n"))

    def test_drop_ins_and_other_files_are_not_queried(self):
        self.unit("poll.service")
        self.unit("poll.service.d/override.conf")
        self.unit("README")
        self.unit("timers.target.wants/poll.timer", {"Triggers": "poll.service"})
        starters, problems = self.starters()
        self.assertEqual((starters, problems), ([("poll.timer", "Triggers", "poll.service")], []))

    def test_a_root_reached_first_through_another_roots_subdirectory_still_counts(self):
        # Round 10: an earlier root's subdirectory links to a later root. Its
        # files are not loaded there, but they are units in the later root.
        later = os.path.join(self.tmp.name, "later-root")
        os.makedirs(later)
        with open(os.path.join(later, "starter.service"), "w") as f:
            f.write("[Unit]\nWants=poll.service\n")
        os.symlink(later, os.path.join(self.user, "aaa-link"))
        os.symlink(later, os.path.join(self.user, "default.target.wants"))
        with open(self.paths, "a") as f:
            f.write(later + "\n")
        self.units["starter.service"] = {"LoadState": "loaded", "Wants": "poll.service"}
        self.save()
        self.assertEqual(self.starters(), ([("starter.service", "Wants", "poll.service")], []))

    def test_templates_are_queried_through_a_probe_instance(self):
        # systemd won't show worker@.service, but an instance of it carries the
        # template's file, drop-ins and .wants/ links.
        self.unit("worker@.service")
        self.unit("worker@.service.d/more.conf")
        self.units["worker@closeout-probe.service"] = {
            "LoadState": "loaded", "OnFailure": "poll.service",
            "FragmentPath": os.path.join(self.user, "worker@.service")}
        self.save()
        self.assertEqual(self.starters(), ([("worker@.service (any instance)", "OnFailure", "poll.service")], []))

    def test_stand_in_shadowed_by_a_real_instance_file_is_a_problem(self):
        # Round 12: systemd prefers a file of the exact instance name.
        self.unit("worker@.service")
        self.unit("worker@closeout-probe.service")
        self.units["worker@closeout-probe.service"] = {
            "LoadState": "loaded", "FragmentPath": os.path.join(self.user, "worker@closeout-probe.service")}
        self.save()
        starters, problems = self.starters()
        self.assertEqual(starters, [])
        self.assertEqual(problems, [f"worker@.service (any instance): the stand-in worker@closeout-probe.service "
                                    f"loaded {self.user}/worker@closeout-probe.service, not the template"])
        # Round 13: a mask on the stand-in's exact name hides the template too.
        os.unlink(os.path.join(self.user, "worker@closeout-probe.service"))
        os.symlink("/dev/null", os.path.join(self.user, "worker@closeout-probe.service"))
        self.units["worker@closeout-probe.service"] = {"LoadState": "masked", "FragmentPath": "/dev/null"}
        self.save()
        self.assertEqual(self.starters(), ([], ["worker@.service (any instance): LoadState=masked"]))
        # Round 14: a drop-in for that exact instance, FragmentPath still the template.
        override = os.path.join(self.user, "worker@closeout-probe.service.d", "override.conf")
        self.units["worker@closeout-probe.service"] = {
            "LoadState": "loaded", "FragmentPath": os.path.join(self.user, "worker@.service"),
            "DropInPaths": "/odd dir/worker@.service.d/all.conf " + override}  # a space in a path, too
        self.save()
        self.assertEqual(self.starters(), ([], ["worker@.service (any instance): the stand-in "
                                                "worker@closeout-probe.service has drop-ins of its own"]))
        # A template-wide drop-in is the template's own configuration: fine.
        self.units["worker@closeout-probe.service"]["DropInPaths"] = os.path.join(self.user, "worker@.service.d",
                                                                                  "all.conf")
        self.units["worker@closeout-probe.service"]["Wants"] = "poll.service"
        self.save()
        self.assertEqual(self.starters(), ([("worker@.service (any instance)", "Wants", "poll.service")], []))

    def test_template_alias_stand_in_loads_the_canonical_template(self):
        # Round 20: worker-alias@.service links to worker@.service; its
        # stand-in loads worker@.service, which is the template, so it counts.
        self.unit("worker@.service")
        os.symlink(os.path.join(self.user, "worker@.service"), os.path.join(self.user, "worker-alias@.service"))
        for base in ("worker", "worker-alias"):
            self.units[f"{base}@closeout-probe.service"] = {
                "LoadState": "loaded", "FragmentPath": os.path.join(self.user, "worker@.service"),
                "Wants": "other.service"}
        self.save()
        self.assertEqual(self.starters(), ([], []))
        self.units["worker-alias@closeout-probe.service"]["Wants"] = "poll.service"
        self.save()
        self.assertEqual(self.starters()[0], [("worker-alias@.service (any instance)", "Wants", "poll.service")])

    def test_instance_built_dependency_that_can_name_the_unit_is_a_problem(self):
        # Round 21: an Accept=yes socket creates worker@<connection>.service,
        # whose OnFailure=cleanup@%i.service names a unit per connection.
        self.unit("worker.socket", {"Triggers": "worker@.service"})
        self.unit("worker@.service")
        self.units["worker@closeout-probe.service"] = {
            "LoadState": "loaded", "FragmentPath": os.path.join(self.user, "worker@.service"),
            "OnFailure": "cleanup@closeout-probe.service", "Wants": "log@worker@closeout-probe.service"}
        self.units["cleanup@conn-7.service"] = {"LoadState": "loaded"}
        self.save()
        self.assertEqual(self.starters("cleanup@conn-7.service"),
                         ([], ["worker@.service (any instance): OnFailure=cleanup@*.service "
                               "names cleanup@conn-7.service for some instance"]))
        self.assertEqual(self.cli("cleanup@conn-7.service").returncode, 2)
        # A unit no instance-built name can match is unaffected.
        self.assertEqual(self.starters(), ([], []))

    def test_aliased_instance_matches_its_canonical_template(self):
        # Round 24: worker-alias@blue.service is worker@blue.service; the
        # socket triggers worker@.service.
        self.unit("worker.socket", {"Triggers": "worker@.service"})
        names = "worker@blue.service worker-alias@blue.service"
        for n in ("worker@blue.service", "worker-alias@blue.service"):
            self.units[n] = {"LoadState": "loaded", "Names": names}
        self.save()
        for n in ("worker@blue.service", "worker-alias@blue.service"):
            self.assertEqual(self.starters(n), ([("worker.socket", "Triggers", "worker@.service")], []), n)

    def test_instances_whose_name_begins_with_a_dot(self):
        # Round 25: worker@.blue.service is an instance (".blue"), not the template.
        self.unit("worker.socket", {"Triggers": "worker@.service"})
        names = "worker@.blue.service worker-alias@.blue.service"
        for n in names.split():
            self.units[n] = {"LoadState": "loaded", "Names": names}
        self.save()
        for n in names.split():
            self.assertEqual(self.starters(n), ([("worker.socket", "Triggers", "worker@.service")], []), n)
        # An instance file with such a name is queried as itself, and one
        # named in a dependency is followed.
        self.unit("worker@.green.service", {"Wants": "poll.service"})
        self.unit("fan.target", {"Wants": "worker@.red.service"})
        self.units["worker@.red.service"] = {"LoadState": "loaded", "OnFailure": "poll.service"}
        self.save()
        self.assertEqual(self.starters(), ([("worker@.green.service", "Wants", "poll.service"),
                                            ("worker@.red.service", "OnFailure", "poll.service")], []))

    def test_unit_name_parts(self):
        p = self.co.unit_parts
        self.assertEqual(p("poll.service"), ("poll", None, ".service"))
        self.assertEqual(p("worker@.service"), ("worker", "", ".service"))
        self.assertEqual(p("worker@.blue.service"), ("worker", ".blue", ".service"))
        self.assertEqual(p("failure-handler@worker@blue.service"), ("failure-handler", "worker@blue", ".service"))
        for bad in ("poll", ".service", "@x.service", "a/b.service", None, 7):
            self.assertIsNone(p(bad), bad)
        self.assertEqual(self.co.template_of("worker@.blue.service"), "worker@.service")
        self.assertIsNone(self.co.template_of("worker@.service"))
        self.assertTrue(self.co.is_template("worker@.service"))
        self.assertFalse(self.co.is_template("worker@.blue.service"))

    def test_stale_definition_is_a_problem(self):
        # Round 26: starter.service was edited on disk to add Wants=poll.service,
        # but systemd still holds the old definition.
        self.unit("starter.service", {"Wants": "other.service", "NeedDaemonReload": "yes"})
        self.assertEqual(self.starters(), ([], ["starter.service: NeedDaemonReload=yes "
                                                "(systemd's definition is older than the files)"]))
        self.assertEqual(self.cli("poll.service").returncode, 2)

    def test_unit_name_beginning_with_a_dash(self):
        # Round 29: -starter.service must reach systemctl as a name, not options.
        self.unit("-starter.service", {"Wants": "poll.service"})
        self.assertEqual(self.starters(), ([("-starter.service", "Wants", "poll.service")], []))
        r = self.cli("poll.service")
        self.assertEqual((r.returncode, r.stdout), (1, "-starter.service: Wants=poll.service\n"))
        # Asking about one takes "--" on the closeout command line too.
        self.units["-starter.service"]["Wants"] = ""
        self.units["-poll.service"] = {"LoadState": "loaded"}
        self.unit("kick.timer", {"Triggers": "-poll.service"})
        r = self.cli("--", "-poll.service")
        self.assertEqual((r.returncode, r.stdout), (1, "kick.timer: Triggers=-poll.service\n"))

    def test_asking_about_a_template_itself(self):
        # Round 30: systemd won't show worker@.service; ask through a stand-in.
        self.unit("worker.socket", {"Triggers": "worker@.service"})
        self.unit("worker@.service")
        self.units["worker@closeout-probe.service"] = {
            "LoadState": "loaded", "FragmentPath": os.path.join(self.user, "worker@.service"),
            "Names": "worker@closeout-probe.service worker-alias@closeout-probe.service"}
        self.unit("other.socket", {"Triggers": "worker-alias@.service"})
        self.save()
        self.assertEqual(self.starters("worker@.service"),
                         ([("other.socket", "Triggers", "worker-alias@.service"),
                           ("worker.socket", "Triggers", "worker@.service")], []))
        r = self.cli("worker@.service")
        self.assertEqual(r.returncode, 1)
        self.assertIn("worker.socket: Triggers=worker@.service", r.stdout)
        # Round 31: a dependency on a concrete instance starts the template too.
        self.unit("group.target", {"Wants": "worker@blue.service worker-alias@green.service other@x.service"})
        self.units["worker@blue.service"] = {"LoadState": "loaded",
                                             "FragmentPath": os.path.join(self.user, "worker@.service")}
        self.units["worker-alias@green.service"] = {"LoadState": "loaded",
                                                    "FragmentPath": os.path.join(self.user, "worker@.service")}
        self.save()
        starters = self.starters("worker@.service")[0]
        self.assertIn(("group.target", "Wants", "worker@blue.service"), starters)
        self.assertIn(("group.target", "Wants", "worker-alias@green.service"), starters)
        self.assertNotIn(("group.target", "Wants", "other@x.service"), starters)
        # Round 32: an instance with a file of its own isn't the template.
        self.unit("solo.target", {"Wants": "worker@solo.service"})
        self.units["worker@solo.service"] = {"LoadState": "loaded",
                                             "FragmentPath": os.path.join(self.user, "worker@solo.service")}
        self.save()
        self.assertNotIn(("solo.target", "Wants", "worker@solo.service"), self.starters("worker@.service")[0])
        # Another template whose instances each start an instance of this one.
        self.unit("feeder@.service")
        self.units["feeder@closeout-probe.service"] = {
            "LoadState": "loaded", "FragmentPath": os.path.join(self.user, "feeder@.service"),
            "Wants": "worker@closeout-probe.service"}
        self.save()
        self.assertIn(("feeder@.service (any instance)", "Wants", "worker@*.service"),
                      self.starters("worker@.service")[0])
        # Round 34: that starter is not also a gap; the CLI exits 1.
        self.assertEqual(self.starters("worker@.service")[1], [])
        self.assertEqual(self.cli("worker@.service").returncode, 1)

    def test_instance_built_prefix_can_name_a_template_target(self):
        # Round 33: Wants=%i@blue.service in feeder@.service starts
        # worker@blue.service from feeder@worker.service.
        self.unit("worker@.service")
        self.units["worker@closeout-probe.service"] = {
            "LoadState": "loaded", "FragmentPath": os.path.join(self.user, "worker@.service")}
        self.unit("feeder@.service")
        self.units["feeder@closeout-probe.service"] = {
            "LoadState": "loaded", "FragmentPath": os.path.join(self.user, "feeder@.service"),
            "Wants": "closeout-probe@blue.service log-closeout-probe.service"}
        self.save()
        starters, problems = self.starters("worker@.service")
        self.assertEqual(starters, [])
        self.assertEqual(problems, ["feeder@.service (any instance): Wants=*@blue.service names "
                                    "worker@.service for some instance"])
        self.assertEqual(self.cli("worker@.service").returncode, 2)

    def test_could_name_instance(self):
        f = self.co.could_name_instance
        self.assertTrue(f("*@blue.service", "worker@.service"))
        self.assertTrue(f("worker@*.service", "worker@.service"))
        self.assertTrue(f("wor*", "worker@.service"))
        self.assertTrue(f("*", "worker@.service"))
        self.assertFalse(f("log-*.service", "worker@.service"))
        self.assertFalse(f("*@blue.socket", "worker@.service"))
        self.assertFalse(f("worker@blue.service", "worker@.service"))  # no wildcard: exact matching applies

    def test_stand_in_name_is_new_on_every_run(self):
        names = {self.co_fresh().PROBE_INSTANCE for _ in range(3)}
        self.assertEqual(len(names), 3)
        for n in names:
            self.assertRegex(n, r"^closeoutprobe[0-9a-f]{12}$")

    def co_fresh(self):
        from test_false_positives import load
        return load()

    def test_instance_with_only_a_wants_directory_is_queried(self):
        # Round 11: worker@blue.target has no file, only worker@blue.target.wants/.
        self.unit("worker@.target")
        self.units["worker@closeout-probe.target"] = {
            "LoadState": "loaded", "FragmentPath": os.path.join(self.user, "worker@.target")}
        os.makedirs(os.path.join(self.user, "worker@blue.target.wants"))
        os.symlink(os.path.join(self.user, "poll.service"),
                   os.path.join(self.user, "worker@blue.target.wants", "poll.service"))
        self.unit("poll.service")
        self.units["worker@blue.target"] = {"LoadState": "loaded", "Wants": "poll.service"}
        self.save()
        self.assertEqual(self.starters(), ([("worker@blue.target", "Wants", "poll.service")], []))

    def test_owner_of_a_drop_in_directory_is_queried(self):
        self.unit("ghost.service.d/start-poll.conf")  # no ghost.service file here
        self.units["ghost.service"] = {"LoadState": "loaded", "Wants": "poll.service"}
        self.save()
        self.assertEqual(self.starters(), ([("ghost.service", "Wants", "poll.service")], []))

    def test_instances_named_only_in_dependencies_are_queried(self):
        # Round 15: worker@blue.service has no file or directory; only
        # start-workers.target names it. Its template's OnFailure=%N handler
        # resolves to a name of its own, which the stand-in can't show.
        self.unit("start-workers.target", {"Wants": "worker@blue.service missing@x.service"})
        self.unit("worker@.service")
        self.units["worker@closeout-probe.service"] = {
            "LoadState": "loaded", "FragmentPath": os.path.join(self.user, "worker@.service"),
            "OnFailure": "failure-handler@worker@closeout-probe.service"}
        self.units["worker@blue.service"] = {"LoadState": "loaded",
                                             "OnFailure": "failure-handler@worker@blue.service",
                                             "Wants": "worker@green.service"}
        self.units["worker@green.service"] = {"LoadState": "loaded", "Triggers": "poll.service"}
        self.save()
        # missing@x.service has no template: not-found, so it starts nothing.
        # worker@blue is found; the template's %N rule could also name the
        # handler for some other instance, which stays a gap (round 21).
        self.assertEqual(self.starters("failure-handler@worker@blue.service"),
                         ([("worker@blue.service", "OnFailure", "failure-handler@worker@blue.service")],
                          ["worker@.service (any instance): OnFailure=failure-handler@worker@*.service "
                           "names failure-handler@worker@blue.service for some instance"]))
        # Discovered instances are followed in turn (worker@green from worker@blue).
        self.assertEqual(self.starters(), ([("worker@green.service", "Triggers", "poll.service")], []))

    def test_query_bound_is_a_problem(self):
        self.co.MAX_UNIT_QUERIES = 3
        self.unit("fan.target", {"Wants": " ".join(f"w@{i}.service" for i in range(10))})
        for i in range(10):
            self.units[f"w@{i}.service"] = {"LoadState": "loaded"}
        self.save()
        problems = self.starters()[1]
        self.assertEqual(problems, ["more than 3 units to query: stopped"])

    def test_masked_units_start_nothing(self):
        os.symlink("/dev/null", os.path.join(self.user, "old.service"))
        self.units["old.service"] = {"LoadState": "masked", "Wants": "poll.service"}
        self.save()
        self.assertEqual(self.starters(), ([], []))

    def test_files_systemd_never_loads_are_not_queried(self):
        # Deeper than the directory and its .wants/.requires/.upholds: not in
        # the map, so a query would come back not-found and be a problem.
        self.unit("backup/old.service")
        self.unit("default.target.wants/nested/deep.service")
        self.unit("default.target.wants/poll.timer", {"Triggers": "poll.service"})
        self.assertEqual(self.starters(), ([("poll.timer", "Triggers", "poll.service")], []))

    def test_instance_is_started_through_its_template(self):
        self.unit("echo.socket", {"Triggers": "echo@.service"})
        self.units["echo@1-2.service"] = {"LoadState": "loaded", "Names": "echo@1-2.service"}
        self.save()
        self.assertEqual(self.starters("echo@1-2.service"), ([("echo.socket", "Triggers", "echo@.service")], []))
        self.assertEqual(self.starters("echo.service"), ([], []))  # not an instance

    def test_linked_unit_files_are_followed(self):
        outside = os.path.join(self.tmp.name, "elsewhere")
        os.makedirs(outside)
        target = os.path.join(outside, "starter.service")
        with open(target, "w") as f:
            f.write("[Unit]\nWants=poll.service\n")
        os.symlink(target, os.path.join(self.user, "starter.service"))
        linked_dir = os.path.join(self.tmp.name, "linked-dir")
        os.makedirs(linked_dir)
        with open(os.path.join(linked_dir, "deep.timer"), "w") as f:
            f.write("[Timer]\n")
        os.symlink(linked_dir, os.path.join(self.user, "default.target.wants"))
        self.units.update({"starter.service": {"LoadState": "loaded", "Wants": "poll.service"},
                           "deep.timer": {"LoadState": "loaded", "Triggers": "poll.service"}})
        self.save()
        starters, problems = self.starters()
        self.assertEqual(problems, [])
        self.assertEqual(starters, [("deep.timer", "Triggers", "poll.service"),
                                    ("starter.service", "Wants", "poll.service")])

    def test_link_loop_ends(self):
        os.symlink(self.user, os.path.join(self.user, "loop.wants"))
        os.symlink(self.user, os.path.join(self.user, "deeper"))
        self.unit("poll.timer", {"Triggers": "poll.service"})
        self.assertEqual(self.starters(), ([("poll.timer", "Triggers", "poll.service")], []))

    # --- fail closed: every gap is a problem, never an empty answer

    def test_failed_query_is_a_problem(self):
        self.unit("poll.timer")
        self.units["poll.timer"] = "FAIL"
        self.save()
        starters, problems = self.starters()
        self.assertEqual(starters, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("poll.timer: systemctl --user show failed", problems[0])

    def test_answer_without_load_state_is_a_problem(self):
        self.unit("poll.timer")
        self.units["poll.timer"] = "SILENT"
        self.save()
        self.assertEqual(self.starters()[1], ["poll.timer: LoadState=missing"])

    def test_unit_systemd_cannot_load_is_a_problem(self):
        self.unit("broken.service", {"LoadState": "bad-setting", "Wants": "poll.service"})
        self.assertEqual(self.starters(), ([], ["broken.service: LoadState=bad-setting"]))

    def test_broken_link_is_a_problem(self):
        os.symlink(os.path.join(self.tmp.name, "gone.service"), os.path.join(self.user, "gone.service"))
        starters, problems = self.starters()
        self.assertEqual(len(problems), 1)
        self.assertIn("gone.service: broken link", problems[0])

    def test_broken_directory_links_are_problems(self):
        gone = os.path.join(self.tmp.name, "gone")
        os.symlink(os.path.join(gone, "wants"), os.path.join(self.user, "default.target.wants"))
        root = os.path.join(self.tmp.name, "listed-root")
        os.symlink(os.path.join(gone, "root"), root)  # a listed directory that is a link to nowhere
        with open(self.paths, "a") as f:
            f.write(root + "\n")
        starters, problems = self.starters()
        self.assertEqual(starters, [])
        self.assertIn(f"{root}: broken link at {root}", problems)
        self.assertTrue(any("default.target.wants" in p for p in problems), problems)
        self.units["poll.service"] = {"LoadState": "loaded"}
        self.save()
        self.assertEqual(self.cli("poll.service").returncode, 2)

    def test_broken_link_higher_up_a_listed_path_is_a_problem(self):
        config = os.path.join(self.tmp.name, "home2", ".config")
        os.makedirs(os.path.dirname(config))
        os.symlink(os.path.join(self.tmp.name, "nowhere"), config)
        with open(self.paths, "a") as f:
            f.write(os.path.join(config, "systemd", "user") + "\n")
        self.assertEqual(self.starters(), ([], [f"{config}/systemd/user: broken link at {config}"]))

    def test_unreadable_drop_in_directory_is_a_problem(self):
        self.unit("starter.service", {"Wants": "other.service"})
        dropins = os.path.join(self.user, "starter.service.d")
        os.makedirs(dropins)
        with open(os.path.join(dropins, "more.conf"), "w") as f:
            f.write("[Unit]\nWants=poll.service\n")
        os.chmod(dropins, 0)
        try:
            if os.access(dropins, os.R_OK):
                self.skipTest("running as root")
            starters, problems = self.starters()
            rc = self.cli("poll.service").returncode
        finally:
            os.chmod(dropins, 0o755)
        self.assertEqual(starters, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("starter.service.d", problems[0])
        self.assertEqual(rc, 2)

    def test_unreadable_drop_in_file_is_a_problem(self):
        self.unit("starter.service", {"Wants": "other.service"})
        locked = os.path.join(self.tmp.name, "wake.conf")
        with open(locked, "w") as f:
            f.write("[Unit]\nWants=poll.service\n")
        os.makedirs(os.path.join(self.user, "starter.service.d"))
        link = os.path.join(self.user, "starter.service.d", "wake.conf")
        os.symlink(locked, link)  # through a link, as the finding had it
        os.chmod(locked, 0)
        try:
            if os.access(locked, os.R_OK):
                self.skipTest("running as root")
            result = self.starters()
            rc = self.cli("poll.service").returncode
        finally:
            os.chmod(locked, 0o644)
        self.assertEqual(result, ([], [f"{link}: unreadable"]))
        self.assertEqual(rc, 2)

    def test_unreadable_directory_is_a_problem(self):
        sub = os.path.join(self.user, "locked.wants")
        os.makedirs(sub)
        os.chmod(sub, 0)
        try:
            if os.access(sub, os.R_OK):
                self.skipTest("running as root")
            problems = self.starters()[1]
        finally:
            os.chmod(sub, 0o755)
        self.assertEqual(len(problems), 1)
        self.assertIn("locked.wants", problems[0])

    def test_listed_directory_behind_a_locked_parent_is_a_problem(self):
        parent = os.path.join(self.tmp.name, "locked-parent")
        inner = os.path.join(parent, "systemd", "user")
        os.makedirs(inner)
        with open(os.path.join(inner, "poll.timer"), "w") as f:
            f.write("[Timer]\n")
        with open(self.paths, "a") as f:
            f.write(inner + "\n")
        os.chmod(parent, 0)
        try:
            if os.access(parent, os.X_OK):
                self.skipTest("running as root")
            starters, problems = self.starters()
        finally:
            os.chmod(parent, 0o755)
        self.assertEqual(starters, [])
        self.assertEqual(len(problems), 1)
        self.assertIn(inner, problems[0])

    def test_link_into_a_locked_directory_is_a_problem(self):
        parent = os.path.join(self.tmp.name, "locked")
        os.makedirs(os.path.join(parent, "inner"))
        for name in ("default.target.wants", "starter.service"):  # a linked directory and a linked file
            os.symlink(os.path.join(parent, "inner", name), os.path.join(self.user, name))
        os.chmod(parent, 0)
        try:
            if os.access(parent, os.X_OK):
                self.skipTest("running as root")
            problems = self.starters()[1]
        finally:
            os.chmod(parent, 0o755)
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(all("Permission denied" in p for p in problems), problems)

    def test_file_where_a_directory_should_be_is_a_problem(self):
        probe = os.path.join(self.tmp.name, "probe")
        open(probe, "w").close()
        with open(self.paths, "a") as f:
            f.write(os.path.join(probe, "user") + "\n")
        starters, problems = self.starters()
        self.assertEqual(starters, [])
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith(os.path.join(probe, "user") + ": Not a directory"), problems)
        self.assertEqual(self.cli("poll.service").returncode, 2)

    def test_dependency_directory_name_that_is_a_file_is_a_problem(self):
        self.unit("starter.service", {"Wants": "other.service"})
        target = os.path.join(self.tmp.name, "plain-file")
        with open(target, "w") as f:
            f.write("[Unit]\nWants=poll.service\n")
        os.symlink(target, os.path.join(self.user, "starter.service.d"))  # a link to a regular file
        open(os.path.join(self.user, "default.target.wants"), "w").close()  # a plain file
        starters, problems = self.starters()
        self.assertEqual(starters, [])
        self.assertEqual(sorted(problems), [f"{self.user}/default.target.wants: not a directory",
                                            f"{self.user}/starter.service.d: not a directory"])
        self.assertEqual(self.cli("poll.service").returncode, 2)

    def test_manager_load_path_is_the_authority(self):
        # Round 27: the running manager loads from a directory the analyzer
        # doesn't list.
        extra = os.path.join(self.tmp.name, "manager only")  # a space in it (round 28)
        os.makedirs(extra)
        with open(os.path.join(extra, "starter.service"), "w") as f:
            f.write("[Unit]\nWants=poll.service\n")
        self.units["starter.service"] = {"LoadState": "loaded", "Wants": "poll.service"}
        self.save()
        with open(os.environ["FAKE_MANAGER_PATHS"], "w") as f:
            f.write(f"{self.user}\n{extra}\n")
        self.assertEqual(self.starters(), ([("starter.service", "Wants", "poll.service")], []))
        open(os.environ["FAKE_MANAGER_FAIL"], "w").close()
        problems = self.starters()[1]
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith("the user manager's UnitPath could not be read"), problems)
        self.assertEqual(self.cli("poll.service").returncode, 2)

    def test_unit_paths_failure_is_a_problem(self):
        open(os.environ["FAKE_UNIT_PATHS_FAIL"], "w").close()
        self.assertEqual(self.starters(), ([], ["systemd-analyze --user unit-paths failed (rc 1)"]))

    def test_query_of_the_unit_itself_failing_is_a_problem(self):
        self.units["poll.service"] = "FAIL"
        self.save()
        starters, problems = self.starters()
        self.assertEqual(starters, [])
        self.assertIn("poll.service: systemctl --user show failed", problems[0])

    def test_missing_directories_are_skipped_quietly(self):
        self.assertFalse(os.path.exists(self.missing))
        self.assertEqual(self.starters(), ([], []))

    # --- the command

    def cli(self, *args):
        return subprocess.run([sys.executable, SCRIPT, "unit-starters", *args], cwd=self.tmp.name,
                              capture_output=True, text=True, timeout=60)

    def test_exit_codes_and_no_files_written(self):
        r = self.cli("poll.service")
        self.assertEqual((r.returncode, r.stdout), (0, "no unit file on disk can start poll.service\n"))
        self.assertIn("by hand: template instances only a script or a person starts by name", r.stderr)
        self.unit("poll.timer", {"Triggers": "poll.service"})
        before = sorted(os.listdir(self.tmp.name))
        r = self.cli("poll.service")
        self.assertEqual((r.returncode, r.stdout), (1, "poll.timer: Triggers=poll.service\n"))
        self.units["other.timer"] = "FAIL"
        self.save()
        self.unit("other.timer")
        r = self.cli("poll.service", "--json")
        self.assertEqual(r.returncode, 2)
        out = json.loads(r.stdout)
        self.assertEqual(out["starters"], [{"unit": "poll.timer", "property": "Triggers", "names": "poll.service"}])
        self.assertEqual(len(out["problems"]), 1)
        self.assertEqual(sorted(os.listdir(self.tmp.name)), before)  # the command writes nothing

    def test_not_a_unit_name_is_refused(self):
        for bad in ("poll", "../poll.service", "poll.conf"):
            r = self.cli(bad)
            self.assertEqual(r.returncode, 2, bad)
            self.assertIn("is not a unit name", r.stderr)


if __name__ == "__main__":
    unittest.main()
