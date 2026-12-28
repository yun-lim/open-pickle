import sys
S="/home/capy/.capy/work/scr-scratch/review224/" if len(sys.argv)<2 else sys.argv[1]
D="android/app/src/test/java/com/openpickle/app/ui/"
def put(name, add, before):
    s=open(D+name).read(); i=s.index(before); i=s.rindex("\n\n",0,i)+1
    open(D+name,"w").write(s[:i]+open(S+add).read()+s[i+1:])
put("ChatScreenTest.kt","chat_tests.kt","    private fun assertCard(name: String)")
put("LiveBubbleTest.kt","bubble_tests.kt","    fun `점은 물결처럼 이어서 움직인다`")
