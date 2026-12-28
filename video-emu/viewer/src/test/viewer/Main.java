package test.viewer;

import android.app.Activity;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Bundle;
import android.util.Log;
import java.io.InputStream;

/** 아무 권한도 없는 다른 앱. 넘겨받은 영상을 끝까지 읽고 재생해 본 결과를 로그에 적는다. */
public class Main extends Activity {
    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        Uri uri = getIntent().getData();
        new Thread(() -> {
            try (InputStream in = getContentResolver().openInputStream(uri)) {
                long all = 0; byte[] part = new byte[65536]; int n;
                while ((n = in.read(part)) > 0) all += n;
                Log.i("VIEWER", "read " + all);
                MediaPlayer player = MediaPlayer.create(this, uri);
                if (player == null) { Log.i("VIEWER", "cannot play"); return; }
                player.setVolume(0, 0);
                player.start(); Thread.sleep(3000);
                Log.i("VIEWER", "length " + player.getDuration() + " at " + player.getCurrentPosition());
                player.release();
            } catch (Throwable error) {
                Log.i("VIEWER", "failed " + error);
            }
        }).start();
    }
}
