use jiff::ZonedDateTime; // to get date
use std::env;
use std::fs::File; // to create
use std::io::Write; // to write

use std::io;

// create markdown file (.md) with default frontmatter
pub fn create_md_file(filename: &str) -> Result<(), Box<dyn std::error::Error>> {
    let cwd = env::current_dir()?;
    let filepath = cwd.join(format!("{filename}.md"));

    let mut file = File::create(filepath)?;

    // front-matter
    let frontmatter =
        format!("---\ntitle: \"{filename}\"\ndata: \nstate: open\npriority: p1\ntags: []\n---\n");

    file.write_all(frontmatter.as_bytes())?;
    Ok(())
}

pub fn get_date() {
    let now = ZonedDateTime::now().date();
    let formatted_date = now.strftime("%d-%m-%Y").to_string();

    println!("{}", formatted_date);
}


// ============== checks =====================

// check whether .flow dir exists or not 
pub fn check_flow_exists() -> io::Result<bool> {
    let cwd = env::current_dir()?;
    let flow_path = cwd.join(".flow");
    if flow_path.is_dir() {
        return Ok(true);
    }
    else {
        println!("fatal: .flow dir not found!. run: flow init");
        return Ok(false);
    }
}




fn main() {
    get_date();
}
