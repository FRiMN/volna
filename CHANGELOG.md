# Changelog

All notable changes to Volna. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.0.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). User-facing release notes
are written separately (see RELEASING.md §4).

## [0.2.0-rc.1] — 2026-12-25

### Added

- **core:** Show background folder sizes in listings
- **core:** Cache folder sizes for the session
- **core:** Make folder sizes optional and sortable
- **settings:** Use numeric spinner for folder-size depth
- **settings:** Group folder-size depth with its switch
- **selection:** Show measured folder sizes
- **selection:** Include folder sizes in header total
- **theme:** Add Terracotta, Loft and Indigo palettes
- **window:** Show active tab path in window title
- **window:** Use the friendly trash name in the window title
- **i18n:** Localize the interface with gettext
- **settings:** Add interface language selector

### Changed

- **i18n:** Make English the source string language

### Fixed

- **files:** Open the listing context menu only on selection
- **files:** Select the right-click target before the menu

## [0.1.0-rc.1] — 2026-12-20

### Added

- **core:** Directory listing engine
- **ui:** Live details listing with per-tab state
- **ui:** Apply the revision 6 type scale
- **ui:** Default the app to the wide interface size
- **ui:** Working tabs, path widget and a leaner workspace
- **ui:** Show file and directory icons in details rows
- **ui:** Open folders on double click with back/forward history
- **view:** Add the per-tab display settings panel
- **view:** Add the «Столбцы» and «Значки» view modes
- **view:** Group the listing by modification date
- **view:** Collapse the date groups in details and icons
- **view:** Open the group menu from the whole strip
- **view:** Route caption clicks through the view and show group summaries
- **ui:** Follow the desktop UI scale and system font
- **view:** Add display presets
- **view:** Open the preset list as a dropdown menu
- **grouping:** Add size grouping on strategy classes
- **window:** Copy the current path from a context menu
- **view:** Show full file names and truncate in the middle
- **view:** Wrap column names and continue overflow columns
- **view:** Let users resize the details size and date columns
- **window:** Hide and restore the side and bottom panels
- **window:** Add the history section to the left panel
- **window:** Add an empty settings window
- **window:** Add the devices section to the left panel
- **files:** Open files on activation and run executables
- **files:** Add the Files panel with a directory tree
- **window:** Remember the side and bottom panel visibility
- **window:** Restore the left panel's active section
- **window:** Add the network section to the left panel
- **trash:** Open the virtual trash and restore items
- **trash:** Emphasize counts and paths in restore dialogs
- **trash:** Empty the trash from the tab and rail menu
- **trash:** Show whether the trash has items on the rail icon
- **trash:** Follow trash changes with a file monitor
- **journal:** Add the event journal
- **theme:** Add a light theme with a settings switch
- **theme:** Add Omarchy-inspired palettes with a theme picker
- **theme:** Add six more Omarchy-inspired palettes
- **theme:** Split the theme list into dark and light groups
- **theme:** Add the four Catppuccin flavours
- **theme:** Add Clarity, a light theme for astigmatism
- **theme:** Add 21 Omarchy-inspired palettes
- **view:** Show media previews in icons and columns
- **view:** Explain failed previews in the journal
- **journal:** Filter the feed by chosen levels
- **files:** Add item context menu with open and delete
- **view:** Show folder content previews
- **panels:** Mark the active tab directory in the files tree
- **view:** Show file type icons from the desktop theme
- **view:** Let folders take their icon from the desktop theme
- **view:** Draw folder collages over the theme's folder icon
- **view:** Add a name filter with literal and fzf modes
- **view:** Move the name filter to the toolbar's right edge
- **panels:** Add directory bookmarks
- **panels:** Add the places panel with configurable visibility and groups
- **view:** Remember the reading position per visited directory
- **panels:** Add the operations panel for file and trash jobs
- **panels:** Resize the side and bottom panels with the mouse
- **files:** Scroll the directory tree horizontally for long names
- **view:** Follow directory changes in open tabs
- **view:** Replace the dense layout with a content zoom — **breaking**
- **view:** Raise the content zoom to 200 % and mark every step — **breaking**
- **view:** Extend the content zoom down to 50 %
- **view:** Show active operation count
- **settings:** Let the app reopen the last directory
- **files:** Hide dot-directories in the files tree
- **panels:** Show free space instead of a usage bar
- **panels:** Show attached removable volumes without a mount point
- **operations:** Run volume mounting as a cancellable operation
- **panels:** Unmount a volume from its row context menu
- **panels:** Safely remove a drive from the row context menu
- **view:** Select listing items in all three modes
- **view:** Select items with a rubber band on empty space
- **panels:** Add a «Выделение» tab to the bottom panel
- **panels:** Remove an object from the selection via the list's row menu
- **files:** Act on the selection from the listing's context menu
- **operations:** Show newest operation first
- **files:** Create empty files and directories
- **selection:** Show folder, file and size totals in the selection toolbar
- **files:** Rename one listing entry from its context menu
- **files:** Give the rename window a title bar so it can be moved
- **files:** Copy and move entries through an in-app clipboard (#64)
- **files:** Drag and drop entries inside the app, dim cut entries (#64)
- **view:** Bind folders to view presets (#66)
- **settings:** Explain where folder bindings are added
- **view:** Collapse folder binding actions under the state row
- **window:** Remember size and position across restarts
- **files:** Support system clipboard and cross-window drag-and-drop
- **view:** Select the folder left when a tab ascends to an ancestor
- **outline:** Add group outline popover with jump-to-group
- **grouping:** Add separate folders group setting
- **app:** Add cropped application icon
- **about:** Add the About window with copyable version
- **cli:** Add the --version flag for release checks
- **app:** Add desktop and AppStream metadata

### Changed

- **core:** Декомпозировать iter_batches на iter_dirents и iter_stats
- **view:** Declare setting sections via SettingsSection enum
- **grouping:** Fold buckets and captions into the strategies
- **grouping:** Key strategies from the registry, not from themselves
- **columns:** Name the pre-layout value BOOTSTRAP_ROWS_PER_COLUMN
- **columns:** Measure the ListView item overhead
- **window:** Fill the restored section through one dispatcher
- **window:** Keep left panel sections in classes
- **naming:** Move location labels out of trash
- **tab:** Gate go_up through can_go_up
- **trash:** Group trash modules and dialog text
- **window:** Remove dead active-tab checks
- **icons:** Reuse tile bands and cap the flat grid pool
- **columns:** Fill only visible columns and keep rows uniform
- **icons:** Fill only visible tile rows
- **icons:** Materialise band tiles only for visible rows
- **window:** Hold the listing reflow during the panel reveal
- **theme:** Load theme metadata from themes.toml
- **theme:** Move all theme data into src/volna/themes/
- **ui:** Serve row tooltips on demand
- **view:** Reuse decoded glyphs in the details table
- **columns:** Build rows only for the columns on screen
- **columns:** Separate the column and its rows from the view
- **columns:** Move the column factory out of the view
- **view:** Draw every folder face in the renderer
- **view:** Stop migrating the removed compact flag
- **settings:** Name the labeled select by what it does
- **window:** Group constructor inputs into snapshot and services
- **window:** Move volume operations into VolumeActions
- **window:** Move the trash place into TrashActions
- Group bookmarks and devices into packages
- Group operations, network and history into packages
- **window:** Move presets and bookmarks into their actions
- Make the section rail a widget
- Make the path field a widget
- Make the tab strip a widget
- Make the toolbar a widget
- Move the resize grips into ResizeHandles
- Move the delete queue into DeleteActions
- Move the left and bottom panels into their own modules
- **view:** Replace folder pin menu with explicit binding actions
- **view:** Remove the apply-changes footer hint
- **view:** Split binding actions into state strategies
- **path:** Remove the go-to-path dropdown
- **view:** Split _restore_settled into place policy and stability check

### Fixed

- **ui:** Center icon glyphs and render them at design sizes
- **view:** Stop the panel from flickering and eating every second click
- **view:** Pan «Столбцы» with either wheel axis
- **view:** Keep the listing canvas out of the View panel
- **view:** Tighten the panel regression test after review
- **view:** Release the tile band's children when it is discarded
- **view:** Use a plain popover for the caption menu
- **view:** Clip narrow tile bands instead of squeezing tiles to zero
- **theme:** Style the scrollbars from the design token
- **view:** Paint the listing with the design canvas
- **view:** Give the panel the design's row rhythm
- **view:** Fit long preset lists on screen
- **view:** Let Enter confirm deleting a preset
- **view:** Close the View panel after choosing a preset
- **window:** Keep the window menu off the header controls
- **view:** Align column rows under a continuous caption band
- **display:** Ignore non-finite numbers in stored settings
- **view:** Resize the column to the right of a dragged edge
- **view:** Trade width between the two columns at a dragged edge
- **view:** Keep the dragged divider under the pointer
- **window:** Keep settings window alive across close
- **launch:** Keep file names from forging log lines
- **columns:** Fill the band height instead of capping at six rows
- **columns:** Defer re-chunk until the panel animation settles
- **trash:** Delete top-level items without entering them
- **ui:** Dismiss popovers on an outside click
- **theme:** Align Catppuccin surfaces with the style guide
- **theme:** Keep Catppuccin menu hover visible
- **theme:** Make weak hover states visible
- **settings:** Cap and scroll the theme list
- **view:** Defer preview requests instead of dropping them
- **view:** Never preview the shared cache's own files
- **view:** Show cache files as their own previews
- **view:** Refuse non-regular files as preview sources
- **files:** Draw the tree twisty with a shipped glyph
- **panels:** Make the left panel title a plain label
- **panels:** Drop inert header actions
- **thumbnails:** Degrade a failed cache write instead of raising
- **view:** Follow icon-theme changes in folder faces
- **settings:** Separate the app theme from the system icon theme
- **view:** Cap the filter query at the maximum name length
- **panels:** Move the bookmark star to the toolbar end
- **view:** Restore the reading position on back and reveal on up
- **rail:** Clear the active icon when the left panel hides
- **view:** Draw the files tree with the neutral folder glyph
- **view:** Draw the files tree with the neutral folder glyph
- **ui:** Unify status bar font
- **view:** Preserve video preview edges
- **panels:** Remove the gap above the bottom panel
- **thumbnails:** Skip in-progress recordings
- **panels:** Refresh «Устройства» when the mount table changes
- **network:** Read a cancelled credential dialog as cancel
- **panels:** Keep the red free-space number readable on hover
- **panels:** Treat the threshold as inclusive and name the low state
- **window:** Keep the left panel header at the panel width
- **panels:** Keep the selection tab permanent, list from two, sort in words
- **view:** Keep the selection when the filter hides objects
- **view:** Keep the selection when a drag starts on a selected item (#64)
- **view:** Carry the pressed selection into the drag regardless of event order (#64)
- **view:** Ctrl-press on a selected item waits for release so Ctrl-drag copies the set (#64)
- **view:** Do not bind a manually configured view
- **view:** Repaint flat icons when thumbnails flag changes
- **view:** Stop styling the header band as the rubber band
- **view:** Rebase folder bindings on rename and clean up review findings
- **view:** Rotate the binding chevron instead of swapping its glyph
- **view:** Keep focus in the binding actions block
- **thumbnails:** Pick a cache class that covers the cropped slot
- **thumbnails:** Skip lost+found folder previews
- **view:** Reveal shows an item wholly, not half-clipped by an edge
- **grouping:** Keep reading position when collapsing groups

[v0.1.0-rc.1]: https://github.com/FRiMN/volna/tree/v0.1.0-rc.1

<!-- generated by git-cliff -->
