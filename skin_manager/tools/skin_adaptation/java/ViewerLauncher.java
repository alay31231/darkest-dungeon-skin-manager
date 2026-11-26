import java.io.File;
import com.badlogic.gdx.Files.FileType;
import com.badlogic.gdx.backends.lwjgl.LwjglApplication;
import com.badlogic.gdx.backends.lwjgl.LwjglApplicationConfiguration;
import com.badlogic.gdx.backends.lwjgl.LwjglPreferences;
import com.badlogic.gdx.files.FileHandle;
import com.esotericsoftware.spine.SkeletonViewer;

/** Bridge for the 2.1.27 viewer, whose main method ignores command arguments. */
public final class ViewerLauncher {
    public static void main(String[] args) throws Exception {
        if (args.length < 2 || args.length > 3)
            throw new IllegalArgumentException("Expected skeleton, private settings directory, optional --check-startup");
        File skeleton = new File(args[0]).getCanonicalFile();
        if (!skeleton.isFile()) throw new IllegalArgumentException("Missing skeleton: " + skeleton);
        File settings = new File(args[1]).getCanonicalFile();
        if (!settings.isDirectory() && !settings.mkdir())
            throw new IllegalStateException("Cannot create viewer settings: " + settings);
        LwjglPreferences preferences = new LwjglPreferences(
            new FileHandle(new File(settings, "spine-skeletontest")));
        preferences.putString("lastFile", skeleton.getPath());
        preferences.flush();
        if (args.length == 3) {
            if (!args[2].equals("--check-startup")) throw new IllegalArgumentException(args[2]);
            System.out.println(new LwjglPreferences(new FileHandle(
                new File(settings, "spine-skeletontest"))).getString("lastFile"));
            return;
        }
        LwjglApplicationConfiguration.disableAudio = true;
        LwjglApplicationConfiguration config = new LwjglApplicationConfiguration();
        config.width = 1000;
        config.height = 720;
        config.title = System.getProperty("dd.skin.viewer.title", "Skeleton Viewer");
        config.allowSoftwareMode = true;
        config.preferencesDirectory = settings.getPath();
        config.preferencesFileType = FileType.Absolute;
        LwjglApplication app = new LwjglApplication(new SkeletonViewer(), config);
        app.postRunnable(() -> System.out.println("DD_ANIMATION_WINDOW_READY"));
    }
}
