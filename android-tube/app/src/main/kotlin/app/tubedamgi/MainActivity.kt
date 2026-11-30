package app.tubedamgi

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.ui.graphics.Color

class MainActivity : ComponentActivity() {
    private val model: AppModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) handleIntent(intent)
        setContent {
            MaterialTheme(colorScheme = Colors) { LibraryScreen(model) }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntent(intent)
    }

    /** YouTube app → 공유 → 튜브담기: start downloading with the current MP3/MP4 choice. */
    private fun handleIntent(i: Intent?) {
        if (i?.action == Intent.ACTION_SEND && (i.type ?: "").startsWith("text")) {
            val text = i.getStringExtra(Intent.EXTRA_TEXT) ?: return
            model.download(text)
            model.say("받기 시작했어요")
        }
    }
}

val Accent = Color(0xFFE53935)

private val Colors = lightColorScheme(
    primary = Accent,
    secondary = Color(0xFF3D5AFE),
    background = Color.White,
    surface = Color.White,
    surfaceVariant = Color(0xFFF5F1F1),
)
