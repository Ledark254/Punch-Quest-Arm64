#!/usr/bin/env python3
"""Turns an armbat source tree into a single-game build that starts the game by itself.

usage: apply_punchquest.py <pack-dir> <armbat-root>
Every edit is anchored on exact text and the script stops with a message if an
anchor is missing, so a source tree that differs from armbat 0.2.0 fails loudly
instead of producing a half-patched build.
"""
import glob, os, shutil, sys

pack, root = sys.argv[1], sys.argv[2]


def path(*p):
    return os.path.join(root, *p)


def edit(rel, old, new, count=1):
    f = path(*rel.split("/"))
    text = open(f, encoding="utf-8").read()
    found = text.count(old)
    if found != count:
        sys.exit(f"ERROR: {rel}: expected {count} match(es), found {found} for:\n{old}")
    open(f, "w", encoding="utf-8").write(text.replace(old, new))
    print("patched", rel)


# 1. the game, the icon
assets = path("app", "src", "main", "assets")
os.makedirs(assets, exist_ok=True)
parts = sorted(glob.glob(os.path.join(pack, "game.part*")))
whole = os.path.join(pack, "game.apk")
if os.path.isfile(whole):
    shutil.copy(whole, assets)
elif parts:
    for p in parts:
        shutil.copy(p, assets)
else:
    sys.exit("ERROR: no game.apk or game.partN in the pack")
drawable = path("app", "src", "main", "res", "drawable-nodpi")
os.makedirs(drawable, exist_ok=True)
shutil.copy(os.path.join(pack, "game_icon.png"), os.path.join(drawable, "game_icon.png"))
print("copied game and icon")

# 2. the loader of the bundled archive
open(path("app", "src", "main", "java", "dev", "armbat", "BundledGame.kt"), "w", encoding="utf-8").write('''package dev.armbat

import android.content.Context
import java.io.InputStream
import java.io.SequenceInputStream
import java.util.Collections

/**
 * A game packed into this build as `assets/game.apk`, or as `game.part1`,
 * `game.part2`, ... that are joined in order when it is read.
 */
object BundledGame {
    private const val WHOLE = "game.apk"
    private const val PART = "game.part"
    private const val PREFS = "armbat.bundled"

    private fun names(context: Context): List<String> {
        val all = runCatching { context.assets.list("")?.toList() }.getOrNull().orEmpty()
        if (WHOLE in all) {
            return listOf(WHOLE)
        }
        return all
            .filter { it.startsWith(PART) }
            .sortedBy { it.removePrefix(PART).toIntOrNull() ?: Int.MAX_VALUE }
    }

    fun present(context: Context): Boolean = names(context).isNotEmpty()

    fun open(context: Context): InputStream {
        val streams = names(context).map { context.assets.open(it) }
        return SequenceInputStream(Collections.enumeration(streams))
    }

    /**
     * Makes sure the bundled archive is in the library and returns its package
     * name, or null if it could not be read. A start after the first one only
     * checks the library, so the archive is copied once per build.
     */
    fun install(context: Context, library: Library): String? {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val build = "${BuildConfig.VERSION_CODE}-${BuildConfig.BUILD_ID}"
        val known = prefs.getString("package", null)
        if (known != null && prefs.getString("build", null) == build &&
            library.read().any { it.packageName == known }
        ) {
            return known
        }
        val app = when (val result = library.importBundled()) {
            is Library.Import.Added -> result.app
            is Library.Import.Duplicate -> result.app
            Library.Import.Unreadable -> return null
        }
        prefs.edit().putString("package", app.packageName).putString("build", build).apply()
        return app.packageName
    }
}
''')
print("wrote BundledGame.kt")

# 3. a separate application id: the updater of the original armbat only runs for
#    "dev.armbat", so this build is never offered a replacement by it
edit("app/build.gradle.kts", 'applicationId = "dev.armbat"', 'applicationId = "dev.armbat.punchquest"')

# 4. name and icon
for rel in ("app/src/main/res/values/strings.xml", "app/src/main/res/values-zh/strings.xml"):
    edit(rel, '<string name="app_name">Armbat</string>', '<string name="app_name">Punch Quest</string>')
edit("app/src/main/AndroidManifest.xml", 'android:icon="@mipmap/ic_launcher"', 'android:icon="@drawable/game_icon"')
edit("app/src/main/AndroidManifest.xml", 'android:roundIcon="@mipmap/ic_launcher_round"', 'android:roundIcon="@drawable/game_icon"')

# 5. the library can import from the bundled archive
edit(
    "app/src/main/java/dev/armbat/Library.kt",
    "    fun import(uri: Uri): Import {\n        val directory = GuestStorage.root()\n",
    "    fun import(uri: Uri): Import =\n"
    "        importFrom { context.contentResolver.openInputStream(uri) }\n\n"
    "    /** The archive packed into this build (see [BundledGame]). */\n"
    "    fun importBundled(): Import = importFrom { BundledGame.open(context) }\n\n"
    "    private fun importFrom(open: () -> java.io.InputStream?): Import {\n"
    "        val directory = GuestStorage.root()\n",
)
edit(
    "app/src/main/java/dev/armbat/Library.kt",
    "            context.contentResolver.openInputStream(uri)?.use { input ->",
    "            open()?.use { input ->",
)

# 6. the launcher starts the bundled game once per cold start
main = "app/src/main/java/dev/armbat/MainActivity.kt"
edit(
    main,
    "    private var launchRequest by mutableStateOf<String?>(null)\n",
    "    private var launchRequest by mutableStateOf<String?>(null)\n"
    "\n    /** True on a cold start of this activity: the bundled game starts by itself. */\n"
    "    private var autoStart = false\n",
)
edit(
    main,
    "        launchRequest = intent?.getStringExtra(EXTRA_LAUNCH)\n",
    "        launchRequest = intent?.getStringExtra(EXTRA_LAUNCH)\n"
    "        autoStart = savedInstanceState == null && launchRequest == null\n",
)
edit(
    main,
    "            refresh()\n        }\n\n        // Dev hook and pinned shortcut:",
    "            if (autoStart && BundledGame.present(this@MainActivity)) {\n"
    "                autoStart = false\n"
    "                val bundled = withContext(Dispatchers.IO) {\n"
    "                    BundledGame.install(this@MainActivity, library)\n"
    "                }\n"
    "                if (bundled != null && launchRequest == null) {\n"
    "                    launchRequest = bundled\n"
    "                }\n"
    "            }\n"
    "            refresh()\n        }\n\n        // Dev hook and pinned shortcut:",
)
print("done")
