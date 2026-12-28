package tap.ctl

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.widget.TextView

/** 비교용. 우리 앱과 상관없는 가장 단순한 알림을 띄운다. how 로 우리 앱의 설정을 하나씩 더한다. */
class Post : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val manager = context.getSystemService(NotificationManager::class.java)
        val title = intent.getStringExtra("title") ?: return manager.cancelAll()
        val how = intent.getStringExtra("how").orEmpty().split("-")
        manager.createNotificationChannel(NotificationChannel("high", "high", NotificationManager.IMPORTANCE_HIGH))
        val open = PendingIntent.getActivity(
            context, 0, Intent(context, Shown::class.java).setAction("tap.$title").putExtra("title", title),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        fun base() = Notification.Builder(context, "high").setSmallIcon(android.R.drawable.ic_dialog_info).setContentTitle(title)
        val note = base().setContentText("$title body").setContentIntent(open).setAutoCancel(true)
        if ("big" in how) note.setStyle(Notification.BigTextStyle().bigText("$title body"))
        if ("once" in how) note.setOnlyAlertOnce(true).setCategory(Notification.CATEGORY_REMINDER)
        if ("public" in how) note.setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(base().build())
        manager.notify(title, 1, note.build())
    }
}

class Shown : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(TextView(this).apply { textSize = 40f; text = "opened ${intent.getStringExtra("title")}"; setPadding(40, 400, 40, 0) })
    }
}
