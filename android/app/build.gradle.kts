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

// Robolectric 은 Android 파일을 시험 도중에 직접 내려받아 서버의 응답에 흔들린다. Gradle 이 받아 캐시하고, 시험은 그것만 읽는다.
val robolectricAndroid by tasks.registering(Sync::class) {
    listOf(libs.robolectric.android34, libs.robolectric.android35).forEach { android ->
        from(configurations.detachedConfiguration(dependencies.create(android.get())).apply { isTransitive = false })
    }
    into(layout.buildDirectory.dir("robolectric-android"))
}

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

    // 화면 시험(Robolectric)이 앱의 글꼴과 색을 읽는다.
    testOptions {
        unitTests.isIncludeAndroidResources = true
        unitTests.all { test ->
            test.maxHeapSize = "3g"
            test.testLogging { events("passed", "failed"); showStandardStreams = true; exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL }
            test.dependsOn(robolectricAndroid)
            test.systemProperty("robolectric.offline", "true")
            test.systemProperty("robolectric.dependency.dir", robolectricAndroid.get().destinationDir.path)
        }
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
    implementation(libs.kotlinx.serialization.json)
    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.robolectric)
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    debugImplementation(platform(libs.androidx.compose.bom))
    debugImplementation("androidx.compose.ui:ui-test-manifest")
    testImplementation(platform(libs.androidx.compose.bom))
    testImplementation(libs.androidx.compose.ui.test.junit4)
}
