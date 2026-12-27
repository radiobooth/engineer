<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/logo-horizontal-on-dark.svg">
  <img alt="Radio Booth" src="../images/logo-horizontal-on-light.svg" width="300">
</picture>

# Playing Radio Booth shows in Music Assistant

[Music Assistant](https://www.music-assistant.io/) plays your music on the speakers around your home, on its own
or with Home Assistant. Radio Booth doesn't connect to it directly. Instead, Radio Booth puts your shows in
**Navidrome** or in **a folder**, and Music Assistant reads them from there, as playlists with the DJ's breaks
in place.

So set up Radio Booth first, as in [Getting started](../getting-started.md), then come back here.

| Your music is in | In Music Assistant |
| --- | --- |
| [Navidrome](navidrome.md) (or gonic) | Shows are playlists: see [With Navidrome](#with-navidrome) |
| [A folder](folder.md) | Shows are playlists, if you add the right folder: see [With a music folder](#with-a-music-folder) |
| [Plex](plex.md) | Not tested yet: see [With Plex](#with-plex) |

## With Navidrome

1. In Music Assistant, open **Settings > Music > Add a music source** and choose **OpenSubsonic Media Server
   Library**.
2. Give it your Navidrome address (for example `http://192.168.1.20:4533`), and the **same user name and
   password you gave Radio Booth**: your shows are that user's playlists.
3. If Radio Booth has a `Radio Booth` library of its own in Navidrome, make sure that user can see it.

## With a music folder

A show's playlist names your songs and the DJ's breaks by where they are from the shows folder. Music Assistant
only finds them if **one** source holds both your music folder and your shows folder.

1. **Keep the two folders side by side in one parent folder**, with the shows folder directly inside it:

   ```
   audio/
     Music/
     Radio Booth shows/
   ```

   If your shows folder is somewhere else, change it on Radio Booth's page: **Change** next to **Change Radio
   Booth's setup**, then **Change folders**. Shows made from then on go there.
2. **Let Music Assistant see the parent folder** (`audio` here), not only your music. As a Home Assistant app,
   add the network share that holds it. In Docker, map it into the container:

   ```yaml
   volumes:
     - /volume1/audio:/media/audio:ro
   ```

3. In Music Assistant, open **Settings > Music > Add a music source**, choose **Local files**, then **Music**,
   and pick the parent folder.

**Already have a source for just your music folder?** Replace it with one for the parent folder. Adding the shows
folder as a second source doesn't work: the show appears, but with only the DJ's breaks in it. Before you
remove a source, note that Music Assistant treats the new one as a new library, so check anything you've set up
there, such as favorites and playlists.

## With Plex

We haven't tested this yet. Music Assistant has a Plex source that reads Plex playlists, so shows may well turn
up there. If you try it, tell us in the [Radio Booth Discord](https://discord.gg/aN2bNKB74y) whether a show has
both its songs and its breaks.

## When a new show turns up

Music Assistant doesn't notice a new show right away: it looks for new playlists **every 12 hours** unless you
change that. In **Settings > System > Background tasks**, find the task that syncs playlists for your source.
From its **⋮** menu you can:

- run it now, to get a show that has just arrived;
- edit its schedule, to have it look more often (every hour, for example).

## Good to know

- **The breaks are in your Music Assistant library too**, as songs named `Break 1`, `Break 2` and so on, so they
  can come up when it plays your whole library at random.
- **Make, remove and archive shows in Radio Booth**, not in Music Assistant.

## If something goes wrong

- **The show isn't there.** Check that your phone says it arrived, then
  [sync the playlists](#when-a-new-show-turns-up). With a music folder, also check that the shows folder is
  directly inside the folder you added: Music Assistant skips playlists deeper down.
- **The show has only the DJ's breaks.** Your music and your shows are in two sources: see
  [With a music folder](#with-a-music-folder).
- Everything else: [If something goes wrong](../getting-started.md#if-something-goes-wrong).

Radio Booth isn't affiliated with Music Assistant or Home Assistant.
