# 사용: copies.sh now|fixed 몇벌. 이미 있는 시험을 이름만 바꿔 여러 벌 만든다.
T=android/app/src/test/java/com/openpickle/app/ui
for c in RuleSheetTest GoogleSheetTest JobSheetTest; do for n in $(seq 1 $2); do
  sed "s/\b$c\b/R$1${n}x$c/" $T/$c.kt > $T/R$1${n}x$c.kt
  [ $1 = fixed ] && sed -i -e 's/createAndroidComposeRule<ComponentActivity>()/createAndroidComposeRule<ComponentActivity>(kotlinx.coroutines.test.StandardTestDispatcher())/' -e "s/^class R/@OptIn(androidx.compose.ui.test.ExperimentalTestApi::class, kotlinx.coroutines.ExperimentalCoroutinesApi::class)\nclass R/" $T/R$1${n}x$c.kt
done; done; ls $T/R$1* | wc -l
