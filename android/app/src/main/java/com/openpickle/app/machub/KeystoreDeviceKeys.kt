package com.openpickle.app.machub

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.security.keystore.StrongBoxUnavailableException
import java.security.GeneralSecurityException
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.ProviderException
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec

private const val PROVIDER = "AndroidKeyStore"

/**
 * Android Keystore 의 P-256 서명 전용 키. 앱 밖으로 꺼낼 수 없다.
 * 승인은 버튼 한 번으로 끝나야 하므로 사용자 인증(지문·PIN)을 요구하지 않는다.
 */
internal class KeystoreDeviceKeys(private val context: Context) : DeviceKeyStore {
    private val keyStore: KeyStore by lazy { KeyStore.getInstance(PROVIDER).apply { load(null) } }

    override fun create(alias: String): DeviceSigner = keystoreCall {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P &&
            context.packageManager.hasSystemFeature(PackageManager.FEATURE_STRONGBOX_KEYSTORE)
        ) {
            try {
                generate(alias, strongBox = true)
                return@keystoreCall checkNotNull(load(alias))
            } catch (_: StrongBoxUnavailableException) {
                // 보안 칩이 이 키를 만들지 못하면 일반 하드웨어 키로 만든다.
            }
        }
        generate(alias, strongBox = false)
        checkNotNull(load(alias))
    }

    private fun generate(alias: String, strongBox: Boolean) {
        val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
        if (strongBox && Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) spec.setIsStrongBoxBacked(true)
        KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, PROVIDER).run {
            initialize(spec.build())
            generateKeyPair()
        }
    }

    override fun load(alias: String): DeviceSigner? {
        val privateKey = keyStore.getKey(alias, null) as? PrivateKey ?: return null
        val publicKey = keyStore.getCertificate(alias)?.publicKey as? ECPublicKey ?: return null
        return KeystoreSigner(privateKey, x963(publicKey))
    }

    override fun delete(alias: String) = keyStore.deleteEntry(alias)
}

/** Keystore 는 하드웨어 오류를 런타임 예외로 던진다. 부르는 쪽이 한 가지로 처리하도록 바꾼다. */
private fun <T> keystoreCall(block: () -> T): T = try {
    block()
} catch (error: ProviderException) {
    throw GeneralSecurityException("Android Keystore", error)
}

private class KeystoreSigner(private val privateKey: PrivateKey, override val publicX963: ByteArray) : DeviceSigner {
    override fun sign(message: ByteArray): ByteArray = keystoreCall {
        val der = Signature.getInstance("SHA256withECDSA").run {
            initSign(privateKey)
            update(message)
            sign()
        }
        derToP1363(der)
    }
}
