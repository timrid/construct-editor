# Changelog

## UNRELEASED
**Bugfixes:**
- Fixed collapsed entries unexpectedly expanding after editing another entry when their hidden children were still expanded.
- Fixed an "invalid item" error when editing an item below an `IfThenElse`, `Switch`, `Select`, `Optional` or `FocusedSeq`.
- Fixed building of `PrefixedArray`, which always failed.
- Fixed metadata (eg. the byte range) of `Enum` values, if the same label occurs multiple times.
- Fixed an error while displaying a `Select` or `Optional` below an `IfThenElse` or `Switch`.
- Fixed an error while reloading, if the list view is enabled for an array in an inactive branch.
- Fixed undo/redo in the `ConstructEditor`. The history was cleared after each successful build, so changes could not be undone. Undo now restores the exact binary data and redo builds it again.
- Fixed "Set to default". The default value is now built immediately and the change can be undone.
- Fixed errors while displaying the rows of an `IfThenElse` or `Switch` after the condition has changed, but the build failed.
- Fixed building after changing a value that decides the active branch of an `IfThenElse` or `Switch` (eg. a `choice` field). The object is kept if the new branch can build it, otherwise a default object of the new branch is created. If this is not possible without changing other data, the build error is shown and the binary data stays unchanged.

## [0.2.0] - 2026-07-30
**Breaking changes:**
- Updated construct-typing dependency to v0.8.1+ and updated the DataClass definitions to reflect the breaking changes. ([#43](https://github.com/timrid/construct-editor/pull/43), [#42](https://github.com/timrid/construct-editor/pull/42))
- Bumped minimum required Python version to 3.10 (previously: 3.8 which has reached end-of-life). ([#39](https://github.com/timrid/construct-editor/pull/39))
- Removed `version.py`, use `importlib.metadata` instead to get the version number. ([#39](https://github.com/timrid/construct-editor/pull/39))

**New features:**
- Optimized Tooltip handling when hovering over a construct in the ConstructEditor. The text is now selectable in the hover tooltip and the tooltip does not automatically disappear after 5s on Windows. ([#46](https://github.com/timrid/construct-editor/pull/46))

**Changes:**
- Updated `wxPython` dependency to >=4.2.2. ([#39](https://github.com/timrid/construct-editor/pull/39))
- Updated `typing_extensions` dependency to >=4.12.0 for Python 3.13 compatibility. ([#39](https://github.com/timrid/construct-editor/pull/39))
- Updated `wrapt` dependency to >=2.2.2 for better typing support. ([#40](https://github.com/timrid/construct-editor/pull/40))
- Fix many typing related issues. ([#42](https://github.com/timrid/construct-editor/pull/42), [#44](https://github.com/timrid/construct-editor/pull/44))

**Bugfixes:**
- Fixed a bug where multiple instances of `WxConstructHexEditor` might share the same default dict, leading to potentially unexpected behavior. ([#42](https://github.com/timrid/construct-editor/pull/42))

**Organizational changes:**
- Switch from `setup.py` to `pyproject.toml`. ([#39](https://github.com/timrid/construct-editor/pull/39))
- Use `uv` as a project management tool and `poe` as a task runner. ([#39](https://github.com/timrid/construct-editor/pull/39))
- Add `pyright`, `ty` and `mypy` for static type checking. ([#39](https://github.com/timrid/construct-editor/pull/39), [#41](https://github.com/timrid/construct-editor/pull/41))
- Add `ruff` for linting. ([#39](https://github.com/timrid/construct-editor/pull/39))
- Add basic unit and integration tests with `pytest`. ([#40](https://github.com/timrid/construct-editor/pull/40))
- Add a CI Pipeline to perform linting, static type checking and unit/integration testing. ([#40](https://github.com/timrid/construct-editor/pull/40))

-------------------------------------------------------------------------------

## [0.1.5] - 2023-07-24
- updated construct-typing dependency to v0.6.*

-------------------------------------------------------------------------------

## [0.1.4] - 2023-06-28
Enhanced ConstructEditor:
- Fixed wrong enum flags name in Python 3.11

-------------------------------------------------------------------------------
## [0.1.3] - 2023-06-01
Enhanced ConstructEditor:
- Fixed wrong enum name in Python 3.11 (#30)

-------------------------------------------------------------------------------
## [0.1.2] - 2023-05-09
- updated construct-typing dependency to v0.5.6

-------------------------------------------------------------------------------
## [0.1.1] - 2023-01-09
Enhanced ConstructEditor:
- `cs.Bytes`, `cs.GreedyBytes`, `cs.Array`, `cs.GreedyRange` now use the length of the object instead of evaluating the length using the saved context. The problem was, that in some cases the context is dyamically created and modified while parsing. So it is not save to use it afterwarts.
- `cs.Struct._subcons` and `cs.FocusedSeq._subcons` are now correctly updated and accessable
- updated construct-typing dependency to v0.5.5

-------------------------------------------------------------------------------
## [0.1.0] - 2023-01-03
Complete refactoring of the code, so that core components of the construct-editor are seperated vom GUI components. That makes it theoretically possible to add multiple GUI frameworks in the future. Besides this the following notable enhancements are implemented:

Enhanced ConstructEditor:
- Any keypress of an printable key will start editing an item. No ENTER or double click is reqired any more.
- Protected entries (starting with _) are not visible in list view if "hide protected" is activated. (#13)
- Implemented checkbox for `cs.Flag`
- Fixed bug with PaddedString (#14)
- Added module "construct_editor.core.custom" for easier addition of custom constructs.
- Show arrays appropriately (use .[number]. instead of .number.) (#18)
- Show full tooltip of the "name" column, which when fields are too long is shown with ellipses. (#18)
- Implemented "Copy" / Ctrl+C (#18)
- Added "Copy path to clipboard" button in the context menu (#18)
- Fixed a bug, when a struct has multiple times the same `Enum` construct. Then the metadata (eg. byte position) of the last parsed enum value is used for all enum values.
- Added exception dialog to show the complete parse/build exception.

Enhanced HexEditor:
- fix crash when selecting or extending selection before the beginning of the hex editor using the shift LEFT and UP arrow keys (#20)
- Add DELETE key to remove a single byte (#20)
- Add INSERT key to add a single byte (#20)
- Add BACK and DELETE key in hex cell editor (#20)
- Add basic arrow keys in hex cell editor doing the same as Escape (#20)
- Optimize paste from clipboard (#17)

-------------------------------------------------------------------------------
## [0.0.19] - 2022-09-07
Enhanced ConstructHexEditor:
- Fixed a bug which leads to "Fatal Python error" as of wxPython 4.2.

-------------------------------------------------------------------------------
## [0.0.18] - 2022-09-07
General:
- Package is now also compatible with Python 3.9 and 3.10

Enhanced ConstructHexEditor:
- Fixed a bug which leads to an exception as of wxPython 4.2.

-------------------------------------------------------------------------------
## [0.0.17] - 2022-08-03
Enhanced ConstructEditor:
- Fixed a bug in conditional constructs (IfThenElse/Switch/FocusedSeq/Select)

-------------------------------------------------------------------------------
## [0.0.16] - 2022-05-11
Enhanced ConstructEditor:
- Added support for
   - `cs.NullStripped`
   - `cs.NullTerminated`
   - `cs.StringEncoded`
   - `cs.BitsSwapped`
   - `cs.Const`
   - `cs.FocusedSeq`
   - `cs.Select`
- Fixed issue: When the users has opened an DVC Editor and clicks somewhere else, the Object-Editor is now closed correcty.
- Fixed issue: Removed recursion bug inside conditional constructs (`cs.IfThenElse`, `cs.Switch`, ...).

Enhanced HexEditor:
- Added thousands separator for byte/bit positions.
- Display `x Bits` insted of `x Bytes` if we are inside a `cs.Bitwise`.
- Fixed issue: When 0 or a multiple of 16 Bytes are shown in the hex editor, then there is no new line for adding data. This is now fixed, and an new line is added.

-------------------------------------------------------------------------------
## [0.0.15] - 2022-01-20
Enhanced ConstructHexEditor:
- added support for `cs.Default`: when right clicking an object with default value the option "Set to default" is availabe
- fixed issue: when sub-hex-panels are created (eg. for bitwiese data), the data is not visible in the root-hex-panel when selecting an item.
- fixed issue: the GUI can completely crash, when the building/parsing takes its time and the user slowly double clicks somewhere else in the DataViewControl

-------------------------------------------------------------------------------
## [0.0.14] - 2021-07-29
Enhanced ConstructHexEditor:
- fixed issue: When the another binary data was set, then the old HexEditors were still displayed.

-------------------------------------------------------------------------------
## [0.0.13] - 2021-07-29
Enhanced ConstructHexEditor:
- fixed stream issues: When selecting the root element, not all data was marked in the HexEditor.

-------------------------------------------------------------------------------
## [0.0.12] - 2021-07-25
Enhanced ConstructEditor:
- added `cs.Compressed`, `cs.Prefixed`
- show Infos about the construct object, when hovering over the type in the DVC
- changed "->" to "." as path seperator

Enhanced HexEditor:
- added read_only mode

Enhanced ConstructHexEditor:
- Show multiple HexEditor's when nested streams are used. This is a usefull feature, if the construct switches from byte- to bit-level to see the single bits. Or when using `cs.Tunnel` for `cs.Compressed` or encryption. So you can see also the uncompressed/decrypted data.

-------------------------------------------------------------------------------
## [0.0.11] - 2021-07-20
Enhanced ConstructEditor:
- added `cs.Checksum`

-------------------------------------------------------------------------------
## [0.0.10] - 2021-07-16
Enhanced ConstructEditor:
- the enter key (in the number block) can be used to finish editing a construct entry
- added `cs.FixedSized` #8 
- changed `cs.Timestamp` a little bit #10 
- fixed wrong Byte-Position in constructs with nested streams #9 

-------------------------------------------------------------------------------
## [0.0.9] - 2021-06-27
Enhanced ConstructEditor:
- multiple speed optimizations for large Arrays
- added support for `cs.Flag`
- replaces "Expand/Collapse all" with "Expand/Collapse children" in the Context menu, which are now only available for `cs.Struct` and `cs.Array`

-------------------------------------------------------------------------------
## [0.0.8] - 2021-06-17
Enhanced ConstructEditor:
- fixing bug, when root construct is a GreedyRange and the "List View" is used
- name of root construct is added to the path

-------------------------------------------------------------------------------
## [0.0.7] - 2021-06-16
Enhanced ConstructEditor:
- added support for `cs.GreedyBytes`
- `cs.Bytes` and `cs.GreedyBytes` are now changeable in the ConstructEditor
- when an object in the ConstructEditor is changed and the binary data is recalculated, then the binary data is parsed again, to recalculate all values that may depend on the changed object (eg. for `cs.Peek`)
- fixed dependency error. wxPython>=4.1.1 is needed. see #2
- `cs.GreedyRange` now also supports "List View"
- some other small bugfixes

-------------------------------------------------------------------------------
## [0.0.6] - 2021-05-24
- changed dependencies to `construct==2.10.67` and `construct-typing==0.5.0`
- changed class names according to `construct-typing==0.5.0`

-------------------------------------------------------------------------------
## [0.0.5] - 2021-05-19
Enhanced ConstructEditor:
- added `cs.Padded`, `cs.Padding` and `cs.Aligned`
- added "ASCII View" Button to ContextMenu for `cs.Bytes`
- fixed bug, when the root construct has a name
- fixed bug, when an exception was thrown, while trying to edit a read-only field

-------------------------------------------------------------------------------
## [0.0.4] - 2021-05-03
Enhanced ConstructEditor:
- edit entrys directly in the DataViewCtrl
- show docs directly in the DataViewCtrl as Tooltip
- show byte position, offset and the path to the selected object in a StatusBar
- added undo/redo
- added a ListView for `cs.Array`
- added shortcuts for copy/paste/expand/collapse
- added the possibility to add custom `cs.Adapter` constructs to the GUI

Enhanced ConstructHexEditor:
- HexEditor Panel can be collapsed to make the ConstructEditor larger

-------------------------------------------------------------------------------
## [0.0.3] - 2021-04-14
reduce wxPython dependency to >=4.1.0

-------------------------------------------------------------------------------
## [0.0.2] - 2021-04-11
Enhanced HexEditor:
- corrected selection of a byte sequence
- added cut/copy/paste of byte sequences
- added undo/redo
- added status bar to show the size and the current selection

-------------------------------------------------------------------------------
## [0.0.1] - 2021-04-05
Initial Version
