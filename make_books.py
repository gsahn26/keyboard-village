"""미리 볼 책을 만들어 output/books.json에 둔다. 비교 실험(compare.py)과는 따로다.

  python make_books.py          아직 없는 책만 만든다
  python make_books.py pbt      그 책만 다시 만든다 (한 권에 Claude를 10번쯤 부름)
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from graph import run
from llm import HERE

KEEP = ("plan", "drafts", "reviews", "log", "book", "usage", "sec")
FILE = HERE / "output/books.json"

if __name__ == "__main__":
    orders = json.loads((HERE / "data/stories.json").read_text(encoding="utf-8"))
    books = json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {}
    todo = [o for o in orders if (o["id"] in sys.argv[1:] if sys.argv[1:] else o["id"] not in books)]
    with ThreadPoolExecutor(3) as pool:
        for o, s in zip(todo, pool.map(run, todo)):
            books[o["id"]] = {"order": o} | {k: s[k] for k in KEEP}
            print(f"\n<{s['book']['title']}> {s['usage']} {s['sec']}초")
            for p in s["book"]["pages"]:
                print(f"{p['page']}. {p['sentence']} [{p['place']}/{p['time']}/{p['mood']}] {p['characters']}")
    FILE.write_text(json.dumps(books, ensure_ascii=False, indent=1), encoding="utf-8")
