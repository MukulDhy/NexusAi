
a = 5
b = 0

try :
    print((a / b))
except:
    print("Fail")

print("hello")


def add(*args):
    # list()
    list1 = list({4,False,0,10, False,"dawd"})
    # total = any
    print(list1)
    total = ""
    for num in args:
        total += num

    return total

print(add("10", "20"))