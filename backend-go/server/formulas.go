package main

import (
	"encoding/json"
	"fmt"
	"regexp"
	"strconv"
	"strings"
)

type formulaNode struct {
	kind string // int, string, call, unary, binary
	intVal int64
	strVal string
	name string
	op string
	args []*formulaNode
	left, right, operand *formulaNode
}

var formulaTokenRe = regexp.MustCompile(`\s+|[0-9]+|"(?:[^"\\]|\\.)*"|[A-Za-z_][A-Za-z0-9_]*|[+\-*/(),]`)

type formulaToken struct{ kind, text string }

func tokenizeFormula(src string) ([]formulaToken, error) {
	var tokens []formulaToken
	pos := 0
	for pos < len(src) {
		loc := formulaTokenRe.FindStringIndex(src[pos:])
		if loc == nil || loc[0] != 0 {
			return nil, apiErr("FORMULA_SYNTAX", "公式字符无效，位置 %d", pos)
		}
		text := src[pos : pos+loc[1]]
		pos += loc[1]
		if strings.TrimSpace(text) == "" {
			continue
		}
		kind := "symbol"
		switch {
		case text[0] >= '0' && text[0] <= '9':
			kind = "int"
		case text[0] == '"':
			kind = "string"
		case (text[0] >= 'A' && text[0] <= 'Z') || (text[0] >= 'a' && text[0] <= 'z') || text[0] == '_':
			kind = "ident"
		}
		tokens = append(tokens, formulaToken{kind, text})
	}
	tokens = append(tokens, formulaToken{"eof", ""})
	return tokens, nil
}

type formulaParser struct {
	tokens []formulaToken
	index  int
}

func (p *formulaParser) current() formulaToken { return p.tokens[p.index] }
func (p *formulaParser) consume(kind, text string) (formulaToken, error) {
	t := p.current()
	if kind != "" && t.kind != kind {
		return t, apiErr("FORMULA_SYNTAX", "公式语法错误：期望 %s，实际 %q", kind, t.text)
	}
	if text != "" && t.text != text {
		return t, apiErr("FORMULA_SYNTAX", "公式语法错误：期望 %q，实际 %q", text, t.text)
	}
	p.index++
	return t, nil
}
func (p *formulaParser) expression() (*formulaNode, error) {
	node, err := p.term()
	if err != nil {
		return nil, err
	}
	for p.current().kind == "symbol" && (p.current().text == "+" || p.current().text == "-") {
		op, _ := p.consume("", "")
		right, err := p.term()
		if err != nil {
			return nil, err
		}
		node = &formulaNode{kind: "binary", op: op.text, left: node, right: right}
	}
	return node, nil
}
func (p *formulaParser) term() (*formulaNode, error) {
	node, err := p.factor()
	if err != nil {
		return nil, err
	}
	for p.current().kind == "symbol" && (p.current().text == "*" || p.current().text == "/") {
		op, _ := p.consume("", "")
		right, err := p.factor()
		if err != nil {
			return nil, err
		}
		node = &formulaNode{kind: "binary", op: op.text, left: node, right: right}
	}
	return node, nil
}
func (p *formulaParser) factor() (*formulaNode, error) {
	if p.current().kind == "symbol" && (p.current().text == "+" || p.current().text == "-") {
		op, _ := p.consume("", "")
		operand, err := p.factor()
		if err != nil {
			return nil, err
		}
		return &formulaNode{kind: "unary", op: op.text, operand: operand}, nil
	}
	return p.primary()
}
func (p *formulaParser) primary() (*formulaNode, error) {
	t := p.current()
	switch {
	case t.kind == "int":
		p.consume("", "")
		n, _ := strconv.ParseInt(t.text, 10, 64)
		return &formulaNode{kind: "int", intVal: n}, nil
	case t.kind == "symbol" && t.text == "(":
		p.consume("", "")
		e, err := p.expression()
		if err != nil {
			return nil, err
		}
		if _, err := p.consume("symbol", ")"); err != nil {
			return nil, err
		}
		return e, nil
	case t.kind == "ident":
		name, _ := p.consume("ident", "")
		if _, err := p.consume("symbol", "("); err != nil {
			return nil, err
		}
		node := &formulaNode{kind: "call", name: name.text}
		for !(p.current().kind == "symbol" && p.current().text == ")") {
			tok := p.current()
			if tok.kind == "string" {
				p.consume("", "")
				var s string
				if err := json.Unmarshal([]byte(tok.text), &s); err != nil {
					return nil, apiErr("FORMULA_SYNTAX", "字符串字面量无效")
				}
				node.args = append(node.args, &formulaNode{kind: "string", strVal: s})
			} else if tok.kind == "int" {
				p.consume("", "")
				n, _ := strconv.ParseInt(tok.text, 10, 64)
				node.args = append(node.args, &formulaNode{kind: "int", intVal: n})
			} else {
				return nil, apiErr("FORMULA_SYNTAX", "函数参数必须为字符串或整数")
			}
			if p.current().kind == "symbol" && p.current().text == "," {
				p.consume("", "")
				continue
			}
			break
		}
		if _, err := p.consume("symbol", ")"); err != nil {
			return nil, err
		}
		return node, nil
	}
	return nil, apiErr("FORMULA_SYNTAX", "公式语法错误：意外符号 %q", t.text)
}

func parseFormula(src string) (*formulaNode, error) {
	if strings.TrimSpace(src) == "" {
		return nil, apiErr("FORMULA_SYNTAX", "公式不能为空")
	}
	tokens, err := tokenizeFormula(src)
	if err != nil {
		return nil, err
	}
	p := &formulaParser{tokens: tokens}
	node, err := p.expression()
	if err != nil {
		return nil, err
	}
	if p.current().kind != "eof" {
		return nil, apiErr("FORMULA_SYNTAX", "公式尾随内容：%s", p.current().text)
	}
	return node, nil
}

type formulaValue struct {
	intVal int64
	strVal string
	isStr  bool
}

func evalFormula(node *formulaNode, resolve func(name string, args []formulaValue) (formulaValue, error)) (formulaValue, error) {
	switch node.kind {
	case "int":
		return formulaValue{intVal: node.intVal}, nil
	case "string":
		return formulaValue{strVal: node.strVal, isStr: true}, nil
	case "call":
		args := make([]formulaValue, 0, len(node.args))
		for _, a := range node.args {
			v, err := evalFormula(a, resolve)
			if err != nil {
				return formulaValue{}, err
			}
			args = append(args, v)
		}
		return resolve(node.name, args)
	case "unary":
		v, err := evalFormula(node.operand, resolve)
		if err != nil {
			return formulaValue{}, err
		}
		if node.op == "-" {
			v.intVal = -v.intVal
		}
		return v, nil
	case "binary":
		l, err := evalFormula(node.left, resolve)
		if err != nil {
			return formulaValue{}, err
		}
		r, err := evalFormula(node.right, resolve)
		if err != nil {
			return formulaValue{}, err
		}
		switch node.op {
		case "+":
			return formulaValue{intVal: l.intVal + r.intVal}, nil
		case "-":
			return formulaValue{intVal: l.intVal - r.intVal}, nil
		case "*":
			return formulaValue{intVal: l.intVal * r.intVal}, nil
		case "/":
			if r.intVal == 0 || l.intVal%r.intVal != 0 {
				return formulaValue{}, apiErr("FORMULA_DIVISION", "报表公式除法必须整除")
			}
			return formulaValue{intVal: l.intVal / r.intVal}, nil
		}
	}
	return formulaValue{}, apiErr("FORMULA_UNSUPPORTED", "不支持的报表公式节点")
}

func formulaToString(v formulaValue) string {
	if v.isStr {
		return v.strVal
	}
	return fmt.Sprintf("%d", v.intVal)
}
