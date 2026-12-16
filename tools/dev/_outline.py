"""Structure outline of the source tree: classes, methods, docstring summaries.

Run with ``python tools/dev/_outline.py [name ...]`` (defaults to every module in
``src``).  Writes a timestamped report and prints its path.
"""
import ast
import io
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(ROOT, "src")


def signature(node):
    """
    Compact ``name(args)`` for a function or class node.

    @param node: ast.FunctionDef / AsyncFunctionDef / ClassDef to summarise
    @returns One-line signature without annotations or default values
    """
    if isinstance(node, ast.ClassDef):
        return "class %s" % node.name
    args = []
    arguments = node.args
    for group in (arguments.posonlyargs, arguments.args):
        args.append(group)
    rendered = [arg.arg for arg in args[0]] if args else []
    if arguments.vararg:
        rendered.append("*" + arguments.vararg.arg)
    elif arguments.kwonlyargs:
        rendered.append("*")
    for arg in arguments.kwonlyargs:
        rendered.append(arg.arg)
    if arguments.kwarg:
        rendered.append("**" + arguments.kwarg.arg)
    return "def %s(%s)" % (node.name, ", ".join(rendered))


def summary(node):
    """
    First line of a node's docstring.

    @param node: ast node that may carry a docstring
    @returns First docstring line, or an empty string
    """
    doc = ast.get_docstring(node)
    if not doc:
        return ""
    for line in doc.splitlines():
        if line.strip():
            return line.strip()[:96]
    return ""


def outline(path, out):
    """
    Write the class/method outline of one module.

    @param path: Path of the module to parse
    @param out: Open report file handle to write to
    """
    with io.open(path, encoding="utf-8") as handle:
        source = handle.read()
    tree = ast.parse(source, path)
    lines = source.splitlines()
    out.write("\n===== %s (%d lines) =====\n" % (
        os.path.basename(path), len(lines)))
    module_doc = ast.get_docstring(tree)
    if module_doc:
        out.write("  %s\n" % module_doc.splitlines()[0][:100])
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            out.write("\n%4d %s\n" % (node.lineno, signature(node)))
            if summary(node):
                out.write("        %s\n" % summary(node))
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    decorators = ",".join(
                        ast.unparse(item) for item in sub.decorator_list)
                    out.write("%4d     %s%s\n" % (
                        sub.lineno,
                        ("@%s " % decorators) if decorators else "",
                        signature(sub)))
                    if summary(sub):
                        out.write("        %s\n" % summary(sub))
                elif isinstance(sub, ast.If):
                    out.write("%4d     <conditional class body>\n" % sub.lineno)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            decorators = ",".join(
                ast.unparse(item) for item in node.decorator_list)
            out.write("%4d %s%s\n" % (
                node.lineno, ("@%s " % decorators) if decorators else "",
                signature(node)))
            if summary(node):
                out.write("        %s\n" % summary(node))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            names = []
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    names.append(target.id)
            if names:
                out.write("%4d %s\n" % (node.lineno, ", ".join(names)))


def main(argv):
    """
    Outline the requested modules.

    @param argv: Module names without ``.py``; empty means every module in src
    @returns Process exit code
    """
    names = [name[:-3] if name.endswith(".py") else name for name in argv]
    if not names:
        names = sorted(os.path.splitext(n)[0] for n in os.listdir(SRC)
                       if n.endswith(".py") and not n.startswith("__"))
    report = os.path.join(ROOT, "logs", "_outline_%d.txt" % int(time.time()))
    with io.open(report, "w", encoding="utf-8") as out:
        for name in names:
            path = os.path.join(SRC, name + ".py")
            if not os.path.isfile(path):
                out.write("\n===== %s: MISSING =====\n" % name)
                continue
            outline(path, out)
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
