"""Test package marker.

Its presence lets the default discovery form find the suite from the project
root:

    python -m unittest discover

Without it, unittest only descends into a directory that is an importable
package, so the bare command would report "Ran 0 tests / OK" and silently
skip everything here.
"""