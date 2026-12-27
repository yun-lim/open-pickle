// Open Pickle Android — app 모듈 (Thin APK: 채팅 UI, 승인 카드, 음성 세션 포그라운드 서비스)
plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

// gradle.properties(또는 ~/.gradle/gradle.properties)에서 개인 런타임 연결 값을 읽는다.
val runtimeUrl: String = (project.findProperty("openpickle.runtimeUrl") as String?)
    ?: "http://10.0.2.2:8000"
val apiToken: String = (project.findProperty("openpickle.apiToken") as String?)
    ?: "dev-token-change-me"

android {
    namespace = "com.openpickle.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.openpickle.app"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"

        buildConfigField("String", "RUNTIME_URL", "\"$runtimeUrl\"")
        buildConfigField("String", "API_TOKEN", "\"$apiToken\"")
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
        }
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.ktx)

    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.graphics)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.compose.material3)
    debugImplementation(libs.androidx.compose.ui.tooling)

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.okhttp)
    // 카메라 권한 없이 맥 등록 QR 을 읽는다. 없는 기기에서는 주소 붙여넣기를 쓴다.
    implementation(libs.play.services.code.scanner)
    constraints {
        implementation(libs.androidx.fragment) {
            because("스캐너가 끌어오는 옛 Fragment 는 권한 요청 결과(ActivityResult)와 맞지 않는다")
        }
    }
    implementation(libs.kotlinx.serialization.json)
    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
}
