set -uo pipefail
cd server && pip install -q -e . 2>&1 | tail -1
python ../ci188/make.py 2>&1 | grep -v "^$"
mkdir -p /tmp/v && cd /tmp/v && dotnet new console --force >/dev/null && dotnet add package DocumentFormat.OpenXml >/dev/null && cp $OLDPWD/../ci188/check.cs Program.cs && dotnet run 2>&1 | cut -c1-400
sudo apt-get update -qq && sudo apt-get install -y -qq libreoffice-writer libreoffice-impress fonts-nanum poppler-utils >/dev/null 2>&1
cd /tmp/made && for f in dates skipped zero tail longcell cols40 bigstart normal mixed checks wide nested titleonly; do for k in docx pptx; do [ -e $f.$k ] && mkdir -p /tmp/pdf/$k && soffice --headless --convert-to pdf --outdir /tmp/pdf/$k $f.$k >/dev/null 2>&1; done; done
for k in docx pptx; do for f in dates skipped zero tail bigstart mixed checks wide nested titleonly; do echo "RES 보이는 글 $f.$k: $(pdftotext -layout /tmp/pdf/$k/$f.pdf - 2>/dev/null | tr -s ' \n\f' ' ' | cut -c1-260)"; done; done
echo "RES 긴 칸 docx: 넣은 표시 400개 가운데 보이는 것 $(pdftotext -raw /tmp/pdf/docx/longcell.pdf - | grep -oE 'M[0-9]{4}' | sort -u | wc -l), 쪽 $(pdfinfo /tmp/pdf/docx/longcell.pdf | sed -n 's/Pages: *//p'), 마지막 줄 $(pdftotext -raw /tmp/pdf/docx/longcell.pdf - | grep -c END9999)"
echo "RES 40칸 docx: 보이는 값 $(pdftotext -raw /tmp/pdf/docx/cols40.pdf - | tr -d ' \n' | grep -oE '10[0-3][0-9]' | sort -u | wc -l)"
cp /tmp/pdf/docx/longcell.pdf /tmp/pdf/docx/dates.pdf /tmp/pdf/docx/cols40.pdf /tmp/made/ 2>/dev/null; true
