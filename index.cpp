

#include <iostream>

#include <string>
#include <vector>

#include <stack>

using namespace std;

int main()
{

    vector<int> numbers = {10, 20, 30};

    cout << numbers[0] << endl;
    numbers[0] = 6;
    cout << numbers[0] << endl;

    const vector<int> &ref = numbers;

    ref[0] = 60;
    cout << ref[0] << endl;

    return 0;
}